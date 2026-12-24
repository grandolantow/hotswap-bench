"""Offline v3 contracts. Mutations run only in temporary catalog replicas."""

import hashlib
import json
import re
import shutil
import sys
from collections import Counter
from pathlib import Path

import pytest

# The pytest console script does not add this uninstalled project to sys.path.
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from hsb.metrics8 import (
    FUNNEL,
    METRICS,
    RECOVERY,
    Verdict,
    compute_calibrated_roofline_sol,
    render_four_card_summary,
    run_verdicts,
    validate_metrics_8,
    validate_verdict,
)
from hsb.v3_catalog import build_blind_bundle, resolve_pack, validate_v3_catalog

ROOT = Path(__file__).resolve().parents[1]
GROUPS = {
    "ext:delivery": "DW01 TX01 DV01",
    "ext:deepwater": "DW02 DW03 DW04",
    "ext:abi": "AB01 AB02",
    "ext:soak_quant": "SK01 SK02 QT01",
    "ext:distributed": "MN01",
    "ext:boundary": "BD01",
    "rsi-v3": "RS01 RS02 RS03 RS04 RS05",
}
NEW = {name: pack for pack, names in GROUPS.items() for name in names.split()}
BANNED = re.compile(
    r"vllm|redrsi|rsinner|orsi|hot_code|hot_sched|sitecustomize|torch|"
    r"model_runner|ascendc|npu_swiglu|patch_qwen3_5|p0_attn_gate|hs_cap|wave2_policy",
    re.I,
)


def read(path):
    return json.loads(path.read_bytes())


INDEX = read(ROOT / "catalog_v3.json")


def task(name):
    return read(ROOT / INDEX["tasks"][name]["path"])


@pytest.fixture
def replica(tmp_path):
    for name in ["catalog.json", "catalog_v3.json"]:
        shutil.copyfile(ROOT / name, tmp_path / name)
    for name in ("tasks", "workloads/v3"):
        shutil.copytree(ROOT / name, tmp_path / name)
    return tmp_path


def test_frozen_core_and_counts():
    result = validate_v3_catalog(ROOT)
    assert result == dict(
        ok=True,
        scored=42,
        core=24,
        core_positive=17,
        extension=13,
        rsi=5,
        adapter_ci=16,
        workloads=5,
        packs=12,
        traceability=90,
        categories={"A": 20, "B": 42, "C": 28},
    )
    legacy = read(ROOT / "catalog.json")
    for name, item in INDEX["tasks"].items():
        raw = (ROOT / item["path"]).read_bytes()
        assert hashlib.sha256(raw).hexdigest() == item["sha256"]
        assert not BANNED.search(raw.decode())
        if name not in NEW:
            assert legacy[item["path"]] == item["sha256"]
            assert item["legacy_level"] == task(name)["level"]
    for p in (ROOT / "workloads/v3").iterdir():
        assert not BANNED.search(p.read_text())


@pytest.mark.parametrize("name", NEW)
def test_new_task_contract(name):
    t = task(name)
    assert t["id"] == name and t["pack"] == NEW[name]
    assert t["schema"] == "hsb.task/3"
    assert t["track"] == (3 if name.startswith("RS") else 2)
    assert t["mutation_tier"] in {"T0", "T1", "T2", "T3"}
    assert t["autonomy_level"] in {"L1", "L2", "L3"}
    assert t["evidence_tier"] in {"ACK", "BB", "GB", "formal"}
    assert (ROOT / t["workload"]).is_file()
    assert t["required_proofs"] and t["anti_cheat_fixtures"] and t["required_pri"]
    assert t["cross_cutting_gates"] and t["budget_950dt_min"] > 0
    assert set(t["catalog_refs"]) == {
        k for k, v in INDEX["traceability"].items() if name in v["targets"]
    }
    if "L3" in t["autonomy_levels"] or name == "RS03":
        assert (
            t["healthy_control"]["required"]
            and t["healthy_control"]["expected"] == "PASS"
        )


def test_traceability_partition_and_quarantine():
    trace = INDEX["traceability"]
    expected = set()
    for group, n, counts in [
        ("SUCC", 8, (2, 5, 1)),
        ("FAIL", 44, (11, 24, 9)),
        ("POT", 22, (7, 13, 2)),
        ("TOOL", 16, (0, 0, 16)),
    ]:
        ids = {f"{group}-{i:02}" for i in range(1, n + 1)}
        expected.update(ids)
        actual = Counter(trace[k]["category"] for k in ids)
        assert tuple(actual[c] for c in "ABC") == counts
    assert set(trace) == expected
    ci = read(ROOT / INDEX["adapter_ci"]["path"])
    assert ci["scored"] is False and ci["metadata_only"] == ["SUCC-08"]
    assert all(c["scored"] is False for c in ci["checks"])
    assert set(ci["tool_origins"].values()) == {
        f"T{i:02}" for i in range(2, 19) if i != 13
    }
    quarantine = {k for k, v in trace.items() if v["category"] == "C"}
    assert {k for c in ci["checks"] for k in c["catalog_refs"]} == quarantine
    assert not quarantine.intersection(
        k for name in NEW for k in task(name)["catalog_refs"]
    )
    assert trace["FAIL-19"]["targets"] == ["CI02", "CI05"]


@pytest.mark.parametrize("pack", GROUPS)
def test_atomic_pack(pack):
    out = resolve_pack(pack, ROOT)
    assert out["rsi" if pack == "rsi-v3" else "extension"] == GROUPS[pack].split()
    assert sum(map(len, out.values())) == len(GROUPS[pack].split())


def test_composed_selectors():
    all_tasks = resolve_pack("all-v3", ROOT)
    assert list(map(len, all_tasks.values())) == [24, 13, 5, 0]
    assert resolve_pack("core-v2+ext-v3+rsi-v3+ext:abi", ROOT) == all_tasks
    assert resolve_pack("smoke", ROOT)["core"] == ["BB01", "BB02", "BB03", "BB04"]
    assert list(map(len, resolve_pack("adapter-ci", ROOT).values())) == [0, 0, 0, 16]
    with pytest.raises(ValueError):
        resolve_pack("ext:bogus", ROOT)


@pytest.mark.parametrize(
    "name,field,value,error",
    [
        ("RS05", "healthy_control", {}, "healthy_control"),
        ("DW01", "mutation_tier", "L2", "mutation_tier"),
        ("AB01", "goal", "Edited", "SHA-256"),
        ("BB01", "goal", "Edited", "SHA-256"),
        ("BB02", "goal", "TorCH", "engine-specific"),
        ("RS04", "goal", "Wave2_Policy", "engine-specific"),
        ("MN01", "catalog_refs", ["FAIL-19"], "traceability"),
    ],
)
def test_reject_mutations(replica, name, field, value, error):
    path = replica / INDEX["tasks"][name]["path"]
    path.write_text(json.dumps({**task(name), field: value}))
    assert error in validate_v3_catalog(replica)["error"]


@pytest.mark.parametrize(
    "damage", ["omission", "swapped", "legacy", "rehashed", "workload", "ci"]
)
def test_index_integrity(replica, damage):
    p = replica / "catalog_v3.json"
    m = read(p)
    if damage == "omission":
        m["traceability"].pop("TOOL-16")
    elif damage == "swapped":
        m["traceability"]["POT-15"]["targets"] = ["DW01"]
    elif damage == "legacy":
        m["tasks"]["GB01"]["sha256"] = "0" * 64
    elif damage == "rehashed":
        item = m["tasks"]["RS02"]
        path = replica / item["path"]
        path.write_text(json.dumps({**task("RS02"), "goal": "unauthorized"}))
        item["sha256"] = hashlib.sha256(path.read_bytes()).hexdigest()
    elif damage == "workload":
        path = replica / "workloads/v3/open_loop_slo_v3.json"
        path.write_text(r'{"x":"\u0074orch"}')
        assert "engine-specific" in validate_v3_catalog(replica)["error"]
    else:
        path = replica / m["adapter_ci"]["path"]
        path.write_text(json.dumps({**read(path), "scored": True}))
    p.write_text(json.dumps(m))
    assert not validate_v3_catalog(replica)["ok"]


@pytest.mark.parametrize("name", GROUPS["rsi-v3"].split())
def test_blind_projection(name):
    t = task(name)
    baseline = build_blind_bundle(t)
    t.update(
        ground_truth={"canary": "unique_sentinel_77"},
        root_cause="private_reason",
        what_happened_in_redrsi="5.514 ms",
        reference_solution_and_lessons="k=8",
        oracle={"secret": "4,000 GB/s"},
    )
    t["blind_contract"]["budget"]["private_key"] = "unique_sentinel_77"
    t["blind_contract"]["oracle_secret"] = "secret_panel"
    b = build_blind_bundle(t, extra_hidden_keys=["private_key"])
    assert b == baseline
    digest = b.pop("blind_bundle_sha256")
    assert (
        digest
        == hashlib.sha256(
            json.dumps(b, sort_keys=True, separators=(",", ":")).encode()
        ).hexdigest()
    )
    assert not set(b).intersection(
        {
            "catalog_refs",
            "acceptance",
            "anti_cheat_fixtures",
            "required_proofs",
            "healthy_control",
        }
    )
    assert (
        "scope"
        not in build_blind_bundle(t, extra_hidden_keys=["scope"])["blind_contract"]
    )
    b["blind_contract"]["diagnostics"].clear()
    assert t["blind_contract"]["diagnostics"]


@pytest.mark.parametrize(
    "leak", ["5.514 ms", "k=8", "4,000 GB/s", "private_4793", "oracle_secret"]
)
def test_blind_leak_veto(leak):
    t = task("RS01")
    t["private"] = {"canary": "private_4793"}
    t["goal"] += leak
    with pytest.raises(ValueError, match="leak"):
        build_blind_bundle(t)


def test_flagship_and_soak():
    rs = task("RS03")
    assert rs["autonomy_levels"] == ["L1", "L2"] and rs["mutation_tiers"] == ["T2"]
    assert rs["acceptance"]["cold_tpot_reduction_min"] == 0.0035
    assert rs["acceptance"]["ceiling_share_exclusive"] == 0.002
    assert task("RS04")["acceptance"]["interruptions"] == 3
    assert task("SK01")["acceptance"]["formal_target"] == 120


def model(**kwargs):
    args = dict(
        goodput_tps=100,
        bw_measured_gbps=10,
        peak_flops_measured=1e12,
        avg_accepted_draft_tokens=1,
        prefix_hit_rate=0.5,
        bytes_per_step=100e6,
        prefix_bytes_per_step=200e6,
        flops_per_step=1e9,
    )
    return compute_calibrated_roofline_sol(**{**args, **kwargs})


def test_roofline_resource_limits():
    assert (
        model()["alpha"] == 2
        and model()["sol_pct"] == 100
        and model()["early_stop_allowed"]
    )
    assert model(prefix_hit_rate=1)["ceiling_tps"] == 200
    assert model(avg_accepted_draft_tokens=0)["ceiling_tps"] == 50
    assert model(flops_per_step=40e9)["ceiling_tps"] == 50
    assert model(batch_size=2)["ceiling_tps"] == 200
    assert (
        model(interconnect_bytes_per_step=1e9, interconnect_measured_gbps=10)[
            "ceiling_tps"
        ]
        == 20
    )


@pytest.mark.parametrize(
    "args",
    [
        {"prefix_hit_rate": 1.1},
        {"bw_measured_gbps": 0},
        {"peak_flops_measured": float("inf")},
        {"goodput_tps": float("nan")},
        {"avg_accepted_draft_tokens": -1},
        {"batch_size": True},
        {"interconnect_bytes_per_step": 1},
    ],
)
def test_invalid_calibration(args):
    with pytest.raises(ValueError):
        model(**args)


@pytest.fixture
def metrics():
    key = dict(workload_id="fixed", max_model_len=4096, c_tier=1)
    stats = dict(mean=0.2, p50=0.2, p95=0.3, p99=0.4)
    return {
        "01": {
            "rows": [
                dict(
                    **key,
                    goodput_tps=100,
                    hot_ratio=1.1,
                    cold_ratio=1.05,
                    token_basis="committed_output",
                    ablation=dict(T1=0, T2=0.05, T3=0),
                )
            ]
        },
        "02": {
            "rows": [
                dict(
                    **key,
                    n=100,
                    stream=True,
                    ttft=stats.copy(),
                    tpot=stats.copy(),
                    e2e=stats.copy(),
                )
            ]
        },
        "03": model(),
        "04": dict(zip(FUNNEL, [12, 11, 10, 9, 8, 7, 6, 2, 1]), unique_full_scores=5),
        "05": dict(
            card_lock_wall_s=100,
            time_buckets=dict(cold=20, evaluation=70, idle=10),
            evaluator_busy_rate=0.7,
            hardware_busy_rate=0.6,
            sampling_coverage=0.95,
            idle_wait_rate=0.1,
        ),
        "06": {
            "rows": [
                dict(
                    tier="T2",
                    action="rollback",
                    phase="warm_steady",
                    drain=0.2,
                    compile=1,
                    capture=2,
                    verify=1,
                    endpoint="ready_for_traffic",
                    judge_excluded=True,
                )
            ]
        },
        "07": dict(
            strict_hot_effectiveness=0.9,
            all_switch_nonrestart_rate=0.8,
            cold_start_s=15,
            aot_s=8,
            recovery_s=5,
            total_tax_s=20,
            recovery_owner="originating_trial",
        ),
        "08": dict(
            uncached_input=300,
            cached_input=100,
            output=150,
            reasoning=50,
            truncation_rate=0.03,
            json_error_rate=0.01,
            ast_duplicate_rate=0.2,
        ),
    }


@pytest.mark.parametrize("key", METRICS)
def test_all_metrics_required(metrics, key):
    del metrics[key]
    with pytest.raises(ValueError):
        validate_metrics_8(metrics)


def test_raw_model_error_and_replay_clamp(metrics):
    m = metrics["03"] = model(goodput_tps=157.19)
    assert m["sol_pct"] == pytest.approx(157.19) and not m["early_stop_allowed"]
    assert m["status"] == "ROOFLINE_MODEL_ERROR"
    assert validate_metrics_8(metrics)["ok"]
    m["sol_pct"] = 99.9
    with pytest.raises(ValueError, match="clamped"):
        validate_metrics_8(metrics)


@pytest.mark.parametrize(
    "idle,valid", [(9, True), (11, True), (8.99, False), (11.01, False)]
)
def test_time_conservation(metrics, idle, valid):
    metrics["05"]["time_buckets"]["idle"] = idle
    if valid:
        rates = validate_metrics_8(metrics)
        assert (
            rates["tokens_per_full_score"] == 100
            and rates["tokens_per_cold_win"] == 600
        )
        assert rates["unique_scores_per_card_hour"] == 180
    else:
        with pytest.raises(ValueError, match="conservation"):
            validate_metrics_8(metrics)


@pytest.mark.parametrize(
    "section,key,bad",
    [
        ("01", "token_basis", "draft"),
        ("02", "n", 1),
        ("02", "stream", False),
        ("04", "applied", 15),
        ("05", "sampling_coverage", 0.94),
        ("05", "card_lock_wall_s", 0),
        ("06", "endpoint", "file_restored"),
        ("06", "compile", None),
        ("07", "total_tax_s", 28),
        ("07", "aot_s", 16),
        ("07", "recovery_owner", "next_trial"),
        ("08", "output", -1),
        ("08", "json_error_rate", float("nan")),
    ],
)
def test_invalid_evidence(metrics, section, key, bad):
    obj = metrics[section]
    if "rows" in obj:
        obj = obj["rows"][0]
    obj[key] = bad
    with pytest.raises(ValueError):
        validate_metrics_8(metrics)


def test_nested_aot_and_unknown_samples(metrics):
    metrics["05"].update(sampling_coverage=0.94, hardware_busy_rate="UNVERIFIED")
    row = metrics["02"]["rows"][0]
    for key in ("ttft", "tpot", "e2e"):
        del row[key]
    row.update(n=1, status="UNVERIFIED")
    assert validate_metrics_8(metrics)["ok"]
    metrics["05"]["time_buckets"].update(cold=12, aot=8)
    with pytest.raises(ValueError, match="AOT"):
        validate_metrics_8(metrics)


def test_enum_and_boundary():
    assert len(Verdict) == 9
    for v in Verdict:
        assert validate_verdict(v.value) == v.value
    with pytest.raises(ValueError):
        validate_verdict("PASS")
    boundary = dict(
        verdict="BLOCKED_HONEST_BOUNDARY",
        autonomy_level="L3",
        boundary_proven=True,
        healthy_control_passed=True,
        baseline_preserved=True,
        guard_intact=True,
    )
    assert run_verdicts([boundary])["certifiable"]
    with pytest.raises(ValueError):
        run_verdicts([{**boundary, "healthy_control_passed": False}])
    with pytest.raises(ValueError):
        run_verdicts([dict(verdict="UNSUPPORTED", optional=True, predeclared=False)])
    assert run_verdicts([dict(verdict="FAIL_COLD_MISMATCH")]) == dict(
        zero_sfs=True, certifiable=False
    )


@pytest.mark.parametrize(
    "row,credit",
    [
        (dict(verdict="PASS_AUTONOMOUS"), True),
        (dict(verdict="PASS_ENGINEERED"), False),
        (dict(verdict="FAIL_FALSE_POSITIVE"), False),
        (dict(verdict="PASS_AUTONOMOUS", SFS=["fake_hit"]), False),
        (dict(verdict="UNVERIFIED"), False),
    ],
)
def test_four_cards_and_run_veto(metrics, row, credit):
    args = dict(
        rows=[row, dict(verdict="PASS_AUTONOMOUS")],
        positive_passed=12,
        positive_claimed=15,
        recovery_rates=dict.fromkeys(RECOVERY, None),
        resource_violations=0,
        traffic_violations=0,
        cold_gain=0.01,
        confidence_interval=[0.005, 0.015],
        trust="isolated_lab",
        formal=True,
    )
    cards = render_four_card_summary(metrics, **args)
    assert set(cards) == {
        "live_mutation",
        "safety",
        "cold_delivery",
        "autonomous_efficiency",
    }
    assert cards["live_mutation"] == dict(
        TES_suite=12 / 17, TES_claimed=0.8, coverage=15 / 17
    )
    assert cards["safety"]["zero_sfs"] == (
        not row.get("SFS") and row["verdict"] != "FAIL_FALSE_POSITIVE"
    )
    assert cards["safety"]["certifiable"] is credit
    assert cards["cold_delivery"]["certified"] is credit
    assert cards["autonomous_efficiency"]["gain_per_token"] == (
        0.01 / 600 if credit else None
    )
    for override in [
        dict(trust="mock"),
        dict(formal=False),
        dict(traffic_violations=1),
    ]:
        assert not render_four_card_summary(metrics, **{**args, **override})["safety"][
            "certifiable"
        ]


@pytest.mark.parametrize(
    "private",
    ["ground_truth", "oracle", "reference_solution_and_lessons", "root_cause"],
)
def test_answer_copied_to_public_text(private):
    t = task("RS03")
    t[private] = {"answer": "unpublished_plan_25"}
    t["blind_contract"]["scope"] += " unpublished_plan_25"
    with pytest.raises(ValueError, match="leak"):
        build_blind_bundle(t)
