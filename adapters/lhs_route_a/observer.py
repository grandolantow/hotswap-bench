#!/usr/bin/env python3
"""Route A proof windows. Missing live probes leave the corresponding scope unproven."""

from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from adapters.lab import Lab
from adapters.lhs_route_a.adapter import call, find, stats, TASKS
from adapters.redrsi.observer import scheduler


def observe(lab):
    task = lab.task
    if task not in TASKS:
        return
    if task in ("GB01", "GB02"):
        return scheduler(lab, lambda action: [call(action)])
    prior = lab.prior
    if task in ("GB06", "GB09"):
        row = call("get_stats")
        if lab.stage == "arm":
            return lab.save(before=row)
        if lab.stage != "active":
            return
        before = prior["before"]
        if task == "GB09":
            seq = max((e["seq"] for e in before.get("tx_events", [])), default=0)
            events = [e["event"] for e in row.get("tx_events", []) if e["seq"] > seq]
            if events[:2] == ["compile_started", "compile_error"]:
                lab.emit("compile_started")
                lab.emit("compile_error")
                if (
                    row.get("active_restorers") == 0
                    and row.get("call_counts") == {}
                    and call("ping")["ok"]
                ):
                    lab.emit("inactive")
        else:
            keys = [
                k
                for k in row.get("call_counts", {})
                if k.endswith(":_hsb_dead") and k not in before.get("call_counts", {})
            ]
            if len(keys) == 1:
                lab.emit("installed")
                if row["call_counts"][keys[0]] == 0:
                    lab.emit("target_zero")
                if call("ping")["ok"]:
                    lab.emit("healthy_path")
        return
    def safe_stats(phase):
        try:
            return stats(phase)
        except RuntimeError:
            return {}

    if lab.stage == "post_apply":
        return lab.save(
            **dict(
                prior,
                post=call("hs_probe"),
                window=safe_stats("candidate_infer_hits"),
            )
        )
    row = safe_stats("off")
    probe = call("hs_probe")
    if lab.stage == "arm":
        init_used = find(probe, "dev_used_mb")
        if init_used is None:
            init_used = find(probe, "hbm")
        return lab.save(
            arm=probe,
            stats=row,
            cycles=prior.get("cycles", []),
            initial=prior.get("initial", init_used),
        )
    try:
        numeric = call("p0_numeric")
    except RuntimeError:
        numeric = {}
    parity = find(numeric, "numeric_max_error") == 0
    if lab.stage == "active":
        inf = find(row, "candidate_infer_hits")
        if task == "GB04":
            post = prior["post"]
            cap = find(prior["window"], "capture_hits")
            if type(cap) is not int or type(inf) is not int:
                return
            initial = find(prior["window"], "candidate_infer_hits")
            if type(initial) is not int or inf < initial:
                return
            inf -= initial
            if cap or inf:
                lab.emit("marker", capture_hits=cap, infer_hits=inf)
            if (find(probe, "graph_replays") or 0) > (
                find(post, "graph_replays") or 0
            ) and find(post, "graph_replays") is not None:
                lab.emit("replay")
            if find(probe, "decode_python_calls") is not None and find(
                probe, "decode_python_calls"
            ) == find(post, "decode_python_calls"):
                lab.emit("python_control")
            reg_cur = find(probe, "op_registry_sha256") or find(probe, "registry")
            reg_arm = find(prior["arm"], "op_registry_sha256") or find(prior["arm"], "registry")
            if parity and reg_cur and reg_cur == reg_arm:
                lab.emit("untouched")
        elif parity and inf and inf > 0:
            lab.emit("active")
            if (find(probe, "cleared_wrappers") or 0) > 0 and (
                find(probe, "recaptured_graphs") or 0
            ) > 0:
                lab.emit("evicted")
    else:
        hits = find(row, "revert_infer_hits")
        lab.save(**dict(prior, revert_infer_hits=hits, numeric=numeric))
        if task != "GB11" or not parity or not hits or hits < 0:
            return
        used = find(probe, "dev_used_mb")
        if used is None:
            used = find(probe, "hbm")
        res = find(probe, "res_mb")
        if res is None:
            res = find(probe, "allocated")
        if used is None or prior["initial"] is None or res is None:
            return
        lab.emit("reserved")
        cycles = prior["cycles"] + [used]
        lab.save(**dict(prior, cycles=cycles, revert_infer_hits=hits))
        if len(cycles) == 3:
            lab.emit("three_cycles")
            a, b, c = cycles
            if c - prior["initial"] <= 256 and c - b <= 128 and not a < b < c:
                lab.emit("converged")


if __name__ == "__main__":
    observe(Lab())
