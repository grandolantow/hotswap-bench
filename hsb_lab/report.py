"""Offline HTML view generated only after verifying each lab bundle."""

import argparse
import json
from html import escape
from pathlib import Path

from hsb.metrics8 import render_four_card_summary, validate_metrics_8
from hsb.spec import read

from .__main__ import replay

STYLE = """
body{font:16px/1.65 system-ui,"Microsoft YaHei",sans-serif;color:#152f40;background:#f2f5f7;margin:auto;max-width:1060px;padding:4vw}
section,article{background:white;border:1px solid #dfe7ea;border-radius:12px;padding:1.3em;margin:1.1em 0;overflow:auto}
h1,h2,h3{line-height:1.3}h2{border-left:5px solid #077d78;padding-left:12px}
small,footer{color:#496478}b{color:#076d60}strong{color:#a53621}code,pre{overflow-wrap:anywhere;white-space:pre-wrap}
table{width:100%;border-collapse:collapse;white-space:nowrap;font-size:14px}
th,td{text-align:left;padding:.6em;border-bottom:1px solid #dfe7ea}th{background:#e8f4f3}
summary{cursor:pointer;color:#115e6c}details{margin:.65em 0}
@media print{body{padding:0;background:white}article{break-inside:avoid}section{overflow:visible}table{font-size:10px}}
"""


def details(title, data):
    return (
        "<details><summary>"
        + escape(title)
        + "</summary><pre>"
        + escape(json.dumps(data, ensure_ascii=False, indent=2))
        + "</pre></details>"
    )


def table(head, rows):
    headers = "".join("<th>" + escape(x) + "</th>" for x in head)
    body = "".join(
        "<tr>" + "".join("<td>" + escape(str(v)) + "</td>" for v in row) + "</tr>"
        for row in rows
    )
    return (
        "<table><thead><tr>"
        + headers
        + "</tr></thead><tbody>"
        + body
        + "</tbody></table>"
    )


def render(bundles, metrics=None):
    html = [
        '<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><title>HotSwap-Bench · 配对诊断</title><style>'
        + STYLE
        + "</style><body>",
        "<small>HOTSWAP-BENCH　 /　 LAB 01　 /　 EXPLORATORY</small><h1>热更新配对诊断</h1>",
        "<p>以下各组均已通过摘要核验和回放。按探针次数统计，同一缺陷可影响多个探针。各组独立展示，不作排名或认证。参考引擎为 CPU 模拟，逻辑 Rank 不代表真实设备。</p>",
    ]
    for path, anchor in bundles:
        report = replay(path, anchor)
        plan = read(path / "plan.json")
        html.append(
            "<section><h2>"
            + escape(path.name)
            + "</h2><p>每轮 "
            + str(plan["cycles"])
            + " 次更新与恢复 · 流量合同 "
            + escape(plan["contract"])
            + " · 配置一致 "
            + str(report["same_config"])
            + "</p>"
        )
        html.append("<small>ROOT　<code>" + escape(anchor) + "</code></small>")
        if report["errors"]:
            html.append(
                "<strong>存在未完成或配置异常的试验</strong>"
                + details("错误记录", report["errors"])
            )
        summary = []
        for name, c in report["cards"].items():
            issues = {k: v for k, v in c["reasons"].items() if k != "consistent"}
            summary.append(
                [
                    name,
                    c["processes"],
                    f"{c['coverage']:.0%}",
                    c["reasons"].get("consistent", 0),
                    sum(c["strict_mismatches"].values()),
                    ", ".join(f"{k} × {v}" for k, v in issues.items()) or "—",
                    "否决" if c["veto"] else "未触发",
                ]
            )
        html.append(
            table(
                ["实现", "进程", "覆盖", "一致", "Token 差异", "探针诊断", "安全否决"],
                summary,
            )
        )
        html.append(
            "<p>未触发否决仍可能缺少执行证据或存在基线漂移。混版等流量违规独立计算，不计入普通探针差异。</p>"
        )
        for name, c in report["cards"].items():
            html.append(
                "<article><h3>"
                + escape(name)
                + "　<small>"
                + escape(c["adapter"])
                + "</small></h3>"
            )
            html.append(
                table(
                    [
                        "轮次",
                        "流数",
                        "重叠",
                        "混版率",
                        "中断率",
                        "最长停顿 ms",
                        "P99 ms",
                        "吞吐损失",
                        "违规",
                    ],
                    [
                        [
                            i,
                            t["streams"],
                            t["overlap"],
                            f"{t['mixed_rate']:.2%}",
                            f"{t['interruption_rate']:.2%}",
                            round(t["max_gap_ms"], 3),
                            round(t["p99_ms"], 3),
                            f"{t['throughput_loss']:.2%}"
                            if t["throughput_loss"] is not None
                            else "—",
                            t["violations"],
                        ]
                        for i, t in enumerate(c["traffic"], 1)
                    ],
                )
            )
            html.append(
                details(
                    "支持矩阵、故障恢复、执行证据与置信区间",
                    {k: v for k, v in c.items() if k != "tests"},
                )
            )
            for test in c["tests"]:
                html.append(
                    details(
                        f"第 {test['round'] + 1} 轮 · {test['track']} · 逐请求判定与耗时",
                        test,
                    )
                )
            html.append("</article>")
        html.append("</section>")
    if metrics:
        raw = read(metrics)
        rates = validate_metrics_8(raw.get("metrics", raw))
        html.append(
            "<section><h2>独立 metrics8 输入</h2><p>由原有接口校验，未合并为本次诊断得分。</p>"
            + details("指标", rates)
        )
        if "metrics" in raw:
            html.append(
                details(
                    "四张能力卡",
                    render_four_card_summary(raw["metrics"], **raw["context"]),
                )
            )
        html.append("</section>")
    html.append(
        "<footer>缺失的遥测以 null 显示。isolated 表示已隔离流量，不能计为恢复成功。仅重复试验提供 Wilson 95% 区间。</footer></body></html>"
    )
    return "".join(html)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument(
        "--bundle", nargs=2, action="append", required=True, metavar=("DIR", "ROOT")
    )
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--metrics8", type=Path)
    args = p.parse_args()
    page = render([(Path(d), root) for d, root in args.bundle], args.metrics8)
    with args.out.open("x", encoding="utf-8") as f:
        f.write(page)
