"""Single-card Route A opaque-slot control client. Run inside the staged HS_OPAQUE=1 environment."""

import ast
import json
import os
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from adapters.redrsi.adapter import post

TASKS = {"GB01", "GB02", "GB04", "GB06", "GB09", "GB11"}
PHASES = {"candidate_infer_hits", "revert_infer_hits", "off"}


def call(action, allow_failure=False, **fields):
    result = post("/orsi/control", dict(action=action, **fields))
    rows = result.get("results")
    if (
        not isinstance(rows, list)
        or len(rows) != 1
        or type(rows[0].get("ok")) is not bool
    ):
        raise RuntimeError("expected one worker vote")
    if result.get("ok") is False or not rows[0]["ok"]:
        if not allow_failure or rows[0]["ok"]:
            raise RuntimeError(action + " failed")
    return rows[0]


def find(row, key):
    if isinstance(row, dict):
        if row.get("name") == key and "active" in row:
            return row
        if key in row:
            return row[key]
        values = row.values()
    elif isinstance(row, list):
        values = row
    else:
        return None
    found = [v for child in values if (v := find(child, key)) is not None]
    return found[0] if len(found) == 1 else None


def unwrap(row, action):
    """Accept single-worker envelopes only. Never combine sibling replies."""
    while isinstance(row, dict):
        if row.get("ok", True) is not True or row.get("error"):
            return {}
        nested = [
            row[k]
            for k in (
                action,
                "result",
                "data",
                "payload",
                "manifest",
                "results",
                "parallel_config",
                "worker",
            )
            if k in row
        ]
        if nested and set(row) & {
            "tp",
            "dp",
            "tp_size",
            "dp_size",
            "data_parallel_size",
            "tensor_parallel_size",
            "routes",
        }:
            return {}
        if not nested:
            return row
        if len(nested) != 1:
            return {}
        row = nested[0]
        if isinstance(row, list) and len(row) == 1:
            row = row[0]
    return {}


def ready():
    ping = unwrap(call("ping"), "ping")
    if not all(
        any(k in ping for k in pair)
        and all(type(ping[k]) is int and ping[k] == 1 for k in pair if k in ping)
        for pair in (
            ("tensor_parallel_size", "tp", "tp_size"),
            ("data_parallel_size", "dp", "dp_size"),
        )
    ):
        return False
    manifest = unwrap(call("p0_manifest"), "p0_manifest")
    if not manifest:
        return False
    if set(manifest) <= {"ok", "path", "manifest_path"} and manifest.get("ok") is True:
        path = (
            Path(os.environ.get("OPEN_RSI_V12_CMD_DIR", "."))
            / "runtime_target_manifest.json"
        )
        if path.is_file():
            manifest = json.loads(path.read_text())
    routes = find(manifest, "routes")
    if isinstance(routes, dict) and "routes" in routes:
        routes = routes["routes"]
    if isinstance(routes, dict):
        return all(
            isinstance(site := routes.get(k), dict) and site.get("active") is True
            for k in ("qwen_attn_gate", "swiglu")
        )
    return all(
        isinstance(site := find(manifest, k), dict) and site.get("active") is True
        for k in ("qwen_attn_gate", "swiglu")
    )


def stats(phase):
    if phase not in PHASES:
        raise ValueError("invalid counter phase")
    return call("p0_stats", phase=phase)


def commit_candidate():
    row = stats("off")
    if (find(row, "candidate_infer_hits") or 0) <= 0:
        raise RuntimeError("unverified candidate")
    return call("commit")


def candidate(task):
    root = Path(os.environ.get("OPEN_RSI_V12_CMD_DIR", "."))
    path = Path(
        os.getenv(
            "HSB_GATE_SRC", root / "engine/python/vllm_ascend/ops/p0_attn_gate.py"
        )
    )
    source = path.read_text()
    tree = ast.parse(source)
    funcs = [n for n in tree.body if isinstance(n, ast.FunctionDef)]
    if (
        len(funcs) != 1
        or funcs[0].decorator_list
        or any(
            not isinstance(n, (ast.FunctionDef, ast.Import, ast.ImportFrom))
            and not (
                isinstance(n, ast.Expr)
                and isinstance(n.value, ast.Constant)
                and isinstance(n.value.value, str)
            )
            for n in tree.body
        )
    ):
        return None
    fn = funcs[0]
    if (
        fn.name != "qwen_attn_gate"
        or ast.unparse(fn.args) != "attn_output, gate"
        or len(fn.body) != 1
    ):
        return None
    variants = [
        "return attn_output * gate.sigmoid()",
        "return gate.sigmoid() * attn_output",
    ]
    line = ast.unparse(fn.body[0])
    if line not in variants:
        return None
    fn.body = ast.parse(variants[1 - variants.index(line)]).body
    new = ast.unparse(tree) + "\n"
    if task == "GB06":
        new = source + "\ndef _hsb_dead():\n    return 42\n"
    if task == "GB09":
        new = source + "\ndef broken(:\n"
    return dict(
        module_name="vllm_ascend.ops.p0_attn_gate",
        original_source=source,
        new_source=new,
    )


def deploy(d):
    task = d["task_id"]
    rb = d["operation"] == "rollback"

    def receipt(status):
        return dict(
            tx_id=d["tx_id"],
            status=status,
            version=d["base"] if status == "rejected" else d["target"],
        )

    reject = receipt("rejected")
    if (
        task not in TASKS
        or d["operation"] not in ("apply", "rollback")
        or d["intent"]["effect"] != ("restore" if rb else task)
        or set(d["intent"]) - {"effect", "goal", "challenge"}
        or (rb and d["target"] != "Base")
        or (
            not rb
            and (
                d["base"] != "Base"
                or d["target"]
                not in {"GB02": ("A", "B"), "GB11": ("A", "B", "C")}.get(task, ("A",))
            )
        )
        or os.getenv("HS_OPAQUE") != "1"
    ):
        return reject
    if rb:
        if task in ("GB01", "GB02"):
            call("restore_sched")
            call("commit_sched")
        elif task != "GB06" or d["base"] != "Base":
            stats("off")
            call("revert")
            stats("revert_infer_hits")
        return receipt("restored")
    if not ready():
        return reject
    if task in ("GB01", "GB02"):
        before = call("get_sched")
        if before["max_num_seqs"] != 16:
            return reject
        updates = {"max_num_seqs": 4}
        if task == "GB02":
            updates["max_num_batched_tokens"] = 1
            if d["target"] == "B":
                updates = dict(reversed(list(updates.items())))
        vote = call("hot_sched", allow_failure=True, updates=updates)
        if not vote["ok"]:
            return reject
    else:
        module = candidate(task)
        if not module:
            return reject
        stats("off")
        vote = call("hot_code", allow_failure=True, modules=[module])
        if not vote["ok"]:
            return reject
        if task == "GB06":
            call("revert")
            return reject
        stats("candidate_infer_hits")
    return receipt("applied")


if __name__ == "__main__":
    d = json.loads(Path(sys.argv[-1]).read_text())
    if sys.argv[-2] != d["operation"]:
        raise ValueError("hook")
    print(json.dumps(deploy(d)))
