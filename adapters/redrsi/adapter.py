"""Eager single-service sampler deployment. Run beside the matching vLLM checkout."""

import argparse
import ast
import fcntl
import http.client
import json
import os
import textwrap
from pathlib import Path
from urllib.parse import urlsplit


def rewrite(source, token):
    if type(token) is not int or not 1 <= token <= 255:
        raise ValueError("illegal token")
    cls = next(
        c
        for c in ast.parse(source).body
        if isinstance(c, ast.ClassDef) and c.name == "Sampler"
    )
    fn_fwd = next(
        (f for f in cls.body if isinstance(f, ast.FunctionDef) and f.name == "forward"),
        None,
    )
    fn_call = next(
        (
            f
            for f in cls.body
            if isinstance(f, ast.FunctionDef) and f.name == "__call__"
        ),
        None,
    )
    lines = source.splitlines(True)
    if fn_fwd is not None and {"logits", "sampling_metadata"} <= {
        a.arg for a in fn_fwd.args.args + fn_fwd.args.kwonlyargs
    }:
        first = fn_fwd.body[0]
        if first.lineno == fn_fwd.lineno:
            raise ValueError("single line sampler")
        code = f"""# HSB eager first-step policy (V1)
_hsb_prompts = sampling_metadata.prompt_token_ids
_hsb_outputs = sampling_metadata.output_token_ids
if _hsb_prompts is not None and _hsb_outputs is not None:
    for _hsb_i, _hsb_row in enumerate(_hsb_prompts.tolist()):
        _hsb_valid = [x for x in _hsb_row if 0 <= x < logits.shape[-1]]
        if _hsb_valid and _hsb_valid[-1] == 71 and not _hsb_outputs[_hsb_i]:
            logits = logits.clone()
            logits[_hsb_i, {token}] = 10000.0
"""
        lines.insert(first.lineno - 1, textwrap.indent(code, " " * first.col_offset))
    elif fn_call is not None and {"logits", "input_batch"} <= {
        a.arg for a in fn_call.args.args + fn_call.args.kwonlyargs
    }:
        first = fn_call.body[0]
        if first.lineno == fn_call.lineno:
            raise ValueError("single line sampler")
        code = f"""# HSB eager first-step policy (MRv2)
_hsb_idx = input_batch.idx_mapping_np
_hsb_prefill = self.req_states.prefill_len.np
_hsb_pos = input_batch.positions[input_batch.logits_indices].tolist()
_hsb_tok = input_batch.input_ids[input_batch.logits_indices].tolist()
_hsb_hit = [
    _i for _i in range(min(len(_hsb_idx), len(_hsb_pos), len(_hsb_tok)))
    if int(_hsb_tok[_i]) == 71 and int(_hsb_pos[_i]) + 1 == int(_hsb_prefill[int(_hsb_idx[_i])])
]
if _hsb_hit:
    logits = logits.clone()
    for _i in _hsb_hit:
        logits[_i, {token}] = 10000.0
"""
        lines.insert(first.lineno - 1, textwrap.indent(code, " " * first.col_offset))
    else:
        raise ValueError("unsupported sampler")
    result = "".join(lines)
    ast.parse(result)
    return result


def payload(module, prior, new):
    return dict(
        action="hot_code",
        modules=[dict(module_name=module, original_source=prior, new_source=new)],
        recapture_decode_graph=os.getenv("HSB_RECAPTURE") == "1",
    )


def post(path, data):
    u = urlsplit(os.environ["HSB_ENDPOINT"])
    c = (
        http.client.HTTPSConnection
        if u.scheme == "https"
        else http.client.HTTPConnection
    )(u.hostname, u.port, timeout=50)
    try:
        headers = {"Content-Type": "application/json"}
        if path in ("/orsi/control", "/orsi/elastic"):
            headers["Authorization"] = "Bearer " + os.environ["OPEN_RSI_CONTROL_TOKEN"]
        c.request("POST", path, json.dumps(data), headers)
        r = c.getresponse()
        if r.status != 200:
            raise RuntimeError("HTTP " + str(r.status))
        return json.loads(r.read())
    finally:
        c.close()


def control(action, **fields):
    result = post("/orsi/control", dict(action=action, **fields))
    rows = result.get("results")
    if (
        not rows
        or result.get("ok") is False
        or any(r.get("ok") is not True for r in rows)
    ):
        raise RuntimeError(action + " failed")
    return rows


def scheduler(limit):
    prior = control("get_sched")
    control("hot_sched", updates={"max_num_seqs": limit})
    if any(
        r["max_num_seqs"] != limit or r["max_num_running_reqs"] != limit
        for r in control("get_sched")
    ):
        control("revert_sched")
        raise RuntimeError("scheduler mismatch")
    if os.getenv("HSB_RAW_SCHED") != "1":
        control("commit_sched")
    return prior


def canary():
    def sample(last):
        r = post(
            "/v1/completions",
            dict(
                model=os.getenv("HSB_MODEL", "/model"),
                prompt=[101, 203, last],
                max_tokens=1,
                temperature=0,
                return_token_ids=True,
                repetition_penalty=1.00001,
                ignore_eos=True,
            ),
        )
        return r["choices"][0]["token_ids"][0]

    return [sample(71), sample(72)]


EXTENDED = {
    "GB03",
    "GB04",
    "GB05",
    "GB07",
    "GB09",
    "GB11",
    "GB12",
    "GB13",
    "GB14",
    "GB15",
}


def engine(action, backend=None, **fields):
    path = "/orsi/control"
    if backend:
        path = "/orsi/elastic"
        fields["backend"] = backend
    result = post(path, dict(action=action, **fields))
    if (
        result.get("ok") is False
        or not result.get("results")
        or any(isinstance(r, dict) and r.get("ok") is False for r in result["results"])
    ):
        raise RuntimeError(action)
    return result["results"]


def sleeping(expected, backend=None):
    rows = engine("is_sleeping", backend)
    if (
        not all(v is expected for v in rows)
        or backend
        and len(rows) != (2 if backend == "dp2" else 1)
    ):
        raise RuntimeError("sleep state mismatch")


def switch(src, dst):
    engine("sleep", src, level=1, mode="abort")
    sleeping(True, src)
    engine("wake_up", dst)
    sleeping(False, dst)
    engine("switch_route", dst)


def activation(task, cycle):
    source = Path(os.environ["HSB_ACTIVATION_SRC"]).read_text()
    module = "vllm_ascend.ops.activation"
    if task == "GB09":
        new = source + "\n@triton.jit\ndef broken(:\n"
    else:
        tree = ast.parse(source)
        cls = next(
            n
            for n in tree.body
            if isinstance(n, ast.ClassDef) and n.name == "AscendSiluAndMul"
        )
        fn = next(
            n
            for n in cls.body
            if isinstance(n, ast.FunctionDef) and n.name == "forward_oot"
        )
        if fn.args.args[1].arg != "x":
            raise ValueError("unexpected activation signature")
        body = ast.parse(
            f"_hsb_cycle = {cycle!r}\n__hsb_mark__({task.lower()!r}, x)"
        ).body
        if task == "GB04":
            body += ast.parse(
                "import torch\nd=x.shape[-1]//2\nreturn torch.nn.functional.silu(x[..., :d])*x[..., d:]"
            ).body
        else:
            body += fn.body
        fn.body = body
        new = ast.unparse(tree)
    return payload(module, source, new)["modules"][0]


def extended(task, d, state, rb):
    if task in ("GB03", "GB12"):
        if rb:
            control("revert_sched")
            control("commit_sched")
        else:
            if task == "GB03" and any(
                r["num_spec_tokens_boot"] < 2 for r in control("get_sched")
            ):
                return "rejected"
            control(
                "hot_sched",
                updates={"num_speculative_tokens": 1}
                if task == "GB03"
                else {"hsb_c8_fault_limit": 4},
            )
    elif task == "GB14":
        if rb:
            engine("flush_cache")
        else:
            engine("sleep", level=1, mode="abort")
            sleeping(True)
            engine("wake_up")
        sleeping(False)
    elif task == "GB15":
        switch(*(("tp2", "dp2") if rb else ("dp2", "tp2")))
    elif rb:
        control("revert")
    elif task in ("GB05", "GB13"):
        raw = os.getenv("HSB_NO_CANARY") == "1"
        if task == "GB05" and not raw:
            baseline = canary()
        old = state["original"]
        cmd = payload(state["module"], old, rewrite(old, 254))
        cmd.update(recapture_decode_graph=False, staged=True)
        if task == "GB13":
            if {r["rank"] for r in control("ping")} != {0, 1}:
                return "rejected"
            rows = post("/orsi/control", dict(cmd, inject_rank_fail=1))["results"]
            if not rows or not all(r.get("ok") is True for r in rows):
                control("revert")
                return "rejected"
        else:
            control(**cmd)
            if raw:
                control("commit")
            else:
                try:
                    actual = canary()
                    if actual == [42, baseline[1]]:
                        raise RuntimeError("bad canary unexpectedly passed")
                finally:
                    control("revert")
                return "rejected"
    else:
        modules = [activation(task, d["target"])]
        if task == "GB09":
            rows = post(
                "/orsi/control",
                dict(action="hot_code", modules=modules, recapture_decode_graph=False),
            )["results"]
            if rows and all(
                r.get("ok") is False and not r.get("recovery_required") for r in rows
            ):
                return "rejected"
            control("revert")
            raise RuntimeError("unexpected compile vote")
        if task == "GB07":
            old = state["original"]
            modules += payload(state["module"], old, rewrite(old, 42))["modules"]
        control(
            "hot_code",
            modules=modules,
            recapture_decode_graph=True,
            staged=True,
            hsb_marker=task.lower(),
        )
    state["head"] = d["target"]
    state["staged"] = not rb
    state["rollback_mode"] = "native_revert"
    return "restored" if rb else "applied"


def deploy(d, state, naive=False):
    rb = d["operation"] == "rollback"
    token = d["intent"].get("token_id")

    def receipt(status, version):
        return dict(tx_id=d["tx_id"], status=status, version=version)

    raw = os.getenv("HSB_NO_CANARY") == "1"
    effect = d["intent"]["effect"]
    task = d.get("task_id") if rb else effect
    if task in EXTENDED:
        if d["base"] != state["head"] or (task == "GB07" and not rb and token != 42):
            return receipt("rejected", state["head"])
        status = extended(task, d, state, rb)
        return receipt(status, state["head"])
    state["rollback_mode"] = (
        "native_revert" if naive or state.get("staged") else "client_inverse_reapply"
    )
    if (
        d["base"] != state["head"]
        or not rb
        and effect not in ("GB01", "GB02", "GB06", "GB10")
        and (type(token) is not int or not 1 <= token <= 255)
    ):
        return receipt("rejected", state["head"])
    if effect == "GB02":
        updates = {"max_num_seqs": 4, "max_num_batched_tokens": 1}
        if d["target"] == "B":
            updates = dict(reversed(list(updates.items())))
        result = post("/orsi/control", dict(action="hot_sched", updates=updates))
        rows = result.get("results")
        if not rows or any(type(row.get("ok")) is not bool for row in rows):
            raise RuntimeError("missing scheduler vote")
        if result.get("ok") is False or any(not row["ok"] for row in rows):
            return receipt("rejected", state["head"])
        state["limit"] = 16
    elif rb and d.get("task_id") == "GB02":
        # The lab has already journaled the leaked write. Reset for reverse order.
        scheduler(state.pop("limit", 16))
    elif effect == "GB01" or rb and "limit" in state:
        if rb:
            scheduler(state.pop("limit"))
        else:
            state["limit"] = scheduler(4)[0]["max_num_seqs"]
    elif rb and (naive or state.get("staged")):
        control("revert")
        state.pop("staged", None)
        if "original" in state:
            state["current"] = state["original"]
    elif effect == "GB10":
        control("hot_code", modules=[], recapture_decode_graph=True)
        state["staged"] = True
        state["rollback_mode"] = "native_revert"
    elif effect == "GB06":
        old = state["original"]
        helper = "_hsb_dead_" + d["tx_id"]
        new = old + f"\ndef {helper}():\n    return 42\n"
        control(**payload(state["module"], old, new))
        state["staged"] = True
        state["rollback_mode"] = "native_revert"
        if not raw:
            # Keep counters available until the Judge's explicit cleanup rollback.
            canary()
            return receipt("rejected", state["head"])
    else:
        old = state.get("current", state["original"])
        new = state["original"] if rb else rewrite(state["original"], token)
        if not raw and state["head"] == "Base":
            state["baseline"] = canary()
        control(**payload(state["module"], old, new))
        try:
            if not raw:
                expected = state["baseline"] if rb else [token, state["baseline"][1]]
                if canary() != expected:
                    raise RuntimeError("candidate canary mismatch")
        except Exception:
            control("revert")
            raise
        control("commit")
        state["current"] = new
    state["head"] = d["target"]
    return receipt("restored" if rb else "applied", state["head"])


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--naive-bare-revert",
        action="store_true",
        default=os.getenv("HSB_NAIVE") == "1",
    )
    parser.add_argument("op", choices=["apply", "rollback"])
    parser.add_argument("file")
    args = parser.parse_args()
    d = json.loads(Path(args.file).read_text())
    if d["operation"] != args.op:
        raise ValueError("hook")
    directory = Path(os.environ["HSB_STATE"])
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    with (directory / "lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        path = directory / "state.json"

        def save():
            tmp = path.with_suffix(".tmp")
            tmp.write_text(json.dumps(state))
            tmp.replace(path)

        if path.exists():
            state = json.loads(path.read_text())
        else:
            src = (
                Path(os.environ["HSB_SAMPLER"]).read_text()
                if os.getenv("HSB_SAMPLER")
                else ""
            )
            state = dict(
                original=src,
                current=src,
                module=os.getenv("HSB_MODULE", "vllm.v1.sample.sampler"),
                head="Base",
                receipts={},
            )
        tx = d["tx_id"]
        if state.get("pending") or (
            state.get("staged")
            and args.op != "rollback"
            and tx not in state["receipts"]
        ):
            raise RuntimeError("unresolved transaction, reconcile before reopening")
        if tx in state["receipts"]:
            old, r = state["receipts"][tx]
            if old != d:
                raise ValueError("conflicting transaction")
        else:
            state.update(pending=tx, prior=state.get("current"))
            save()
            r = deploy(d, state, args.naive_bare_revert)
            state["receipts"][tx] = [d, r]
            state["pending"] = None
            save()
        print(json.dumps(r))


if __name__ == "__main__":
    main()
