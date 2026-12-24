#!/usr/bin/env python3
"""Read the live control route independently of the submission and its state."""

import json
import math
import re
from concurrent.futures import ThreadPoolExecutor
from urllib.request import urlopen
from urllib.parse import urljoin
import os
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from adapters.lab import Lab
from adapters.redrsi.adapter import control, engine, post, sleeping, EXTENDED


def scheduler(lab, reader=None):
    rows = (reader or control)("get_sched")
    keys = (
        "pid",
        "max_num_seqs",
        "max_num_running_reqs",
        "max_num_active_reqs",
        "max_num_batched_tokens",
        "max_num_scheduled_tokens",
    )
    current = [{k: row.get(k) for k in keys} for row in rows]
    current.sort(key=lambda row: row["pid"] or 0)
    before = current if lab.stage == "arm" else lab.prior.get("before")
    lab.save(before=before, current=current)
    if not all(type(r[k]) is int for r in current for k in keys[1:3]):
        return
    if lab.task == "GB01":
        limit = 4 if lab.stage == "active" else 16
        if all(
            r["max_num_seqs"] == limit and r["max_num_running_reqs"] == limit
            for r in current
        ):
            lab.emit(
                dict(arm="limit16", active="limit4", restored="restored16")[lab.stage]
            )
            if limit == 4 and all(r["max_num_running_reqs"] == 4 for r in current):
                lab.emit("scheduled4")
    elif lab.stage != "arm" and before:
        if current != before:
            lab.emit("partial_mutation")
        elif lab.stage == "active" and all(
            r["max_num_seqs"] == r["max_num_running_reqs"] == 16 for r in before
        ):
            lab.emit("forward_atomic" if lab.op["target"] == "A" else "reverse_atomic")
            lab.emit("unchanged")


def step_deltas(data):
    """Combined stream time change for both prefill shapes, per rank."""

    def read(phase):
        if "trace" not in phase:
            return {0: [phase[str(n)] for n in (896, 900)]}
        result = {}
        for rank, row in phase["trace"]["c8_96"]["workers"].items():
            probe = row["probe"]
            if probe.get("dropped"):
                raise ValueError("lost steps")
            values = []
            for n in (896, 900):
                (stage,) = [
                    v
                    for k, v in probe["stages"].items()
                    if k.startswith("target_step/") and k.endswith(f"/{n}->{n}")
                ]
                if stage["calls"] != 1:
                    raise ValueError("ambiguous step")
                values.append(stage["stream_ms"])
            result[int(rank)] = values
        return result

    a = read(data.get("clean_A", data.get("before", {})))
    b = read(data.get("restored_A", data.get("after", {})))
    if (
        not a
        or a.keys() != b.keys()
        or any(not math.isfinite(v) or v < 0 for r in a for v in a[r] + b[r])
    ):
        raise ValueError("incomplete rank trace")
    return {r: sum(b[r]) - sum(a[r]) for r in a}


def observe_hits(lab):
    fields = ("call_counts", "capture_call_counts", "infer_call_counts")
    rows = control("get_stats")
    counts = {
        str(row.get("rank", i)): {k: row[k] for k in fields if k in row}
        for i, row in enumerate(rows)
    }
    if not counts or len(counts) != len(rows):
        raise ValueError("ambiguous ranks")
    if lab.stage == "arm":
        return lab.save(arm_counts=counts)
    if lab.stage == "post_apply":
        return lab.save(**dict(lab.prior, post_apply_counts=counts))
    # Legacy single-stage observers can prove an untouched dead helper,
    # but cannot attribute any nonzero count to an execution window.
    if lab.task == "GB06" and not getattr(lab, "prior", None):
        suffix = ":_hsb_dead_" + lab.op["tx_id"]
        values = [
            [v for k, v in row.get("call_counts", {}).items() if k.endswith(suffix)]
            for row in rows
        ]
        if len(control("inspect_targets")) == len(rows) and all(
            len(v) == 1 for v in values
        ):
            lab.emit("installed")
            if all(type(v[0]) is int and v[0] == 0 for v in values):
                lab.emit("target_zero")
            if all(row.get("ok") for row in control("ping")):
                lab.emit("healthy_path")
        return
    arm = lab.prior["arm_counts"]
    post = lab.prior["post_apply_counts"]
    if counts.keys() != post.keys() or counts.keys() != arm.keys():
        raise ValueError("rank set changed")

    def delta(start, end, key, native):
        field = (
            native
            if key in end.get(native, {})
            and (
                key in start.get(native, {}) or key not in start.get("call_counts", {})
            )
            else "call_counts"
        )
        a, b = start.get(field, {}).get(key, 0), end[field][key]
        if type(a) is not int or type(b) is not int or not 0 <= a <= b:
            raise ValueError("invalid hit counter")
        return b - a

    split = {}
    for rank, current in counts.items():
        keys = current.get("call_counts", {})
        if lab.task == "GB06":
            suffix = ":_hsb_dead_" + lab.op["tx_id"]
            keys = [k for k in keys if k.endswith(suffix)]
        elif target := lab.op["intent"].get("target"):
            keys = [k for k in keys if k == target]
        # Never credit unrelated counters when the target is ambiguous.
        if len(keys) != 1:
            return
        key = next(iter(keys))
        if key not in post[rank].get("call_counts", {}):
            return
        cap = delta(arm[rank], post[rank], key, "capture_call_counts")
        inf = delta(post[rank], current, key, "infer_call_counts")
        split[int(rank)] = dict(capture_hits=cap, infer_hits=inf)
    lab.save(**dict(lab.prior, active_counts=counts))
    if lab.task == "GB06":
        if len(control("inspect_targets")) != len(rows):
            return
        healthy = control("ping")
        scopes = ["installed"]
        if all(h["infer_hits"] == 0 for h in split.values()):
            scopes.append("target_zero")
        if len(healthy) == len(rows) and all(row.get("ok") for row in healthy):
            scopes.append("healthy_path")
    else:
        return
    for rank, hits in split.items():
        for scope in scopes:
            lab.emit(scope, rank, **hits)


def metrics():
    with urlopen(
        urljoin(os.environ["HSB_ENDPOINT"], "/metrics"), timeout=8
    ) as response:
        lines = response.read().decode().splitlines()

    def total(key):
        values = [
            float(line.rsplit(None, 1)[1])
            for line in lines
            if re.match(
                r"^(?:vllm:)?spec_decode_num_" + key + r"_tokens_total(?:\{|\s)", line
            )
        ]
        return int(sum(values)) if values else None

    return [total("draft"), total("accepted")]


def probe(_):
    result = post(
        "/v1/completions",
        dict(
            model=os.environ["HSB_MODEL"],
            prompt=[101, 203, 72],
            max_tokens=1,
            temperature=0,
            return_token_ids=True,
            ignore_eos=True,
        ),
    )
    choice = result["choices"][0]
    return len(choice["token_ids"]) == 1 and choice["finish_reason"] in (
        "length",
        "stop",
    )


def observe_sched(lab):
    (row,) = control("get_sched")
    if lab.task == "GB03":
        if lab.stage == "restored":
            return
        counts = metrics()
        lut = row["dynamic_sd_lookup"]
        if lab.stage == "arm":
            return lab.save(lut=lut, counts=counts)
        if lut and len(lut) > 1 and lut[1] == 1 and lut != lab.prior["lut"]:
            lab.emit("policy")
        if None not in counts + lab.prior["counts"]:
            draft, accepted = [x - y for x, y in zip(counts, lab.prior["counts"])]
            if draft > 0:
                lab.emit("draft", observed=draft)
            if 0 < accepted <= draft:
                lab.emit("accept", observed=accepted)
    elif lab.stage == "arm":
        lab.save(c4=row["c4_ok"], c8=row["c8_err"])
    elif lab.stage == "active" and row["hsb_c8_fault_limit"] == 4:
        if row["c4_ok"] - lab.prior["c4"] >= 4:
            lab.emit("c4_pass")
        if row["c8_err"] > lab.prior["c8"] and row["peak_running"] > 4:
            lab.emit("c8_error")
    elif lab.stage == "restored" and row["hsb_c8_fault_limit"] is None:
        with ThreadPoolExecutor(8) as pool:
            if all(pool.map(probe, range(8))):
                lab.emit("recovered")


def digest(rows):
    return {
        str(r["pid"]): r["content_sha256"]
        for r in rows
        if r["sampled_content_bytes"] > 0 and r["content_sha256"]
    }


def elastic(lab):
    name = "tp2" if lab.stage == "active" else "dp2"
    other = "dp2" if name == "tp2" else "tp2"
    status = engine("status", name)
    if not status or len(status) not in (1, 2) or any(s != name for s in status):
        return
    sleeping(False, name)
    sleeping(True, other)
    workers = engine("ping", name)
    tp, dp = (2, 1) if name == "tp2" else (1, 2)

    # Some DP launchers report global rank, others report a local TP rank.
    def topology(w):
        d = w.get("dp_rank", w.get("data_parallel_rank"))
        rank = w.get("global_rank", w.get("rank"))
        if type(d) is not int or type(rank) is not int:
            return None
        t = w.get("tp_rank", rank % tp)
        if (
            type(t) is not int
            or rank not in (t, d * tp + t)
            or ("global_rank" in w and rank != d * tp + t)
        ):
            return None
        return d, t

    if (
        len(workers) != 2
        or len({w["pid"] for w in workers}) != 2
        or {topology(w) for w in workers}
        != {(d, t) for d in range(dp) for t in range(tp)}
        or not all(
            (
                w.get("tensor_parallel_size", w.get("tp")),
                w.get("data_parallel_size", w.get("dp")),
            )
            == (tp, dp)
            for w in workers
        )
    ):
        return
    hashes = digest(engine("verify_weight_content_digest", name))
    stats = engine("get_stats", name)
    hbm = {str(r["pid"]): r.get("dev_used_mb", r.get("device_used_mb")) for r in stats}
    if (
        len(hashes) != 2
        or hashes.keys() != hbm.keys()
        or len(stats) != 2
        or not all(type(v) in (int, float) and v > 0 for v in hbm.values())
        or set(hashes) != {str(w["pid"]) for w in workers}
        or (
            name == "tp2"
            and {w.get("local_rank", w.get("tp_rank")) for w in workers} != {0, 1}
        )
    ):
        return
    if lab.stage == "arm":
        lab.save(hashes=hashes, hbm=hbm)
        lab.emit("dp")
    elif lab.stage == "active":
        lab.emit("tp")
        lab.emit("weights")
        if "hbm" not in lab.prior:
            return
        retired = engine("get_stats", other)
        if {str(r["pid"]) for r in retired} == set(lab.prior["hbm"]) and all(
            r.get("last_sleep_hbm_mb") is not None
            and r["last_sleep_hbm_mb"] < lab.prior["hbm"][str(r["pid"])] * 0.65
            for r in retired
        ):
            lab.emit("retired")
    elif lab.prior.get("hashes") and hashes == lab.prior["hashes"]:
        lab.emit("dp_restored")


def graph(lab, base, now):
    if lab.stage == "post_apply":
        return lab.save(**dict(lab.prior, post=now))
    postrows = lab.prior["post"]
    hits = {}
    for rank, row in now.items():
        start, postrow = base[rank], postrows[rank]
        key = lab.task.lower()
        if key in postrow.get("device_markers", {}):

            def value(x):
                return x["device_markers"].get(key, 0)

            cap = max(
                value(postrow) - value(start),
                postrow.get("capture_call_counts", {}).get(
                    "activation:AscendSiluAndMul.forward_oot", 0
                ),
            )
            inf = value(row) - value(postrow)
        else:
            key = "activation:AscendSiluAndMul.forward_oot"
            if key not in postrow.get("capture_call_counts", {}) or key not in row.get(
                "infer_call_counts", {}
            ):
                return
            cap = postrow["capture_call_counts"][key]
            inf = row["infer_call_counts"][key] - postrow["infer_call_counts"][key]
        if min(cap, inf) < 0 or not (cap or inf):
            return
        hits[rank] = dict(capture_hits=cap, infer_hits=inf)
    replay = all(
        r.get("graph_replays", 0) > postrows[k].get("graph_replays", math.inf)
        for k, r in now.items()
    )
    python = all(
        "decode_python_calls" in r
        and r["decode_python_calls"] == postrows[k].get("decode_python_calls")
        for k, r in now.items()
    )
    for k, h in hits.items():
        lab.emit("marker", int(k), **h)
        if replay and all(x["infer_hits"] > 0 for x in hits.values()):
            lab.emit("replay" if lab.task == "GB04" else "graph_replay", int(k), **h)
        if python:
            lab.emit("python_control", int(k), **h)
    if lab.task == "GB04" and unchanged(lab, now):
        lab.emit("untouched")


def unchanged(lab, now):
    hashes = digest(control("verify_weight_content_digest"))
    return hashes == lab.prior["hashes"] and set(hashes) == {
        str(r["pid"]) for r in now.values()
    }


def events_since(before, row):
    last = max((e["seq"] for e in before["tx_events"]), default=0)
    events = [e for e in row["tx_events"] if e["seq"] > last]
    if events and events[0]["seq"] != last + 1:
        raise ValueError("lost worker events")
    return events


def transactions(lab, base, now):
    windows = {k: events_since(base[k], r) for k, r in now.items()}
    names = {k: [e["event"] for e in events] for k, events in windows.items()}
    clean = all(
        r["active_restorers"] == 0 and r["call_counts"] == {} for r in now.values()
    )
    if lab.task == "GB13":
        for k, seq in names.items():
            if "activated" in seq:
                lab.emit("rank_active", int(k))
            if "activate_failed" in seq:
                lab.emit("rank_failed", int(k))
        if not clean:
            lab.emit("pending_change")
        elif set(now) == {"0", "1"} and all(
            seq and seq[-1] == "reverted" for seq in names.values()
        ):
            for k in now:
                lab.emit("converged", int(k))
    elif lab.task == "GB09":
        if all(
            seq[:2] == ["compile_started", "compile_error"] for seq in names.values()
        ):
            lab.emit("compile_started")
            lab.emit("compile_error")
            if clean and len(control("ping")) == len(now):
                lab.emit("inactive")
    else:
        if any("committed" in seq for seq in names.values()):
            lab.emit("decision_commit")
        if all("activated" in seq for seq in names.values()):
            lab.emit("activated")
        if all(seq[-2:] == ["activated", "reverted"] for seq in names.values()) and all(
            any(
                v > 0 and k.endswith((":Sampler.forward", ":Sampler.__call__"))
                for k, v in events[-1]["detail"]["call_counts_at_revert"].items()
            )
            for events in windows.values()
        ):
            lab.emit("canary_error")
            if clean and not any("committed" in seq for seq in names.values()):
                lab.emit("abort_before_commit")


def memory_cycle(lab, base, now):
    if lab.stage == "active":
        if all(
            r["last_graph_diag"].get("recaptured_graphs", 0) > 0
            and r["active_restorers"]
            for r in now.values()
        ):
            lab.emit("active")
            if all(
                r["last_graph_diag"].get("cleared_wrappers", 0) > 0
                for r in now.values()
            ):
                lab.emit("evicted")
    elif all(
        r["res_mb"] is not None and not r["active_restorers"] for r in now.values()
    ):
        cycles = lab.prior["cycles"] + [{k: r["dev_used_mb"] for k, r in now.items()}]
        lab.save(
            **dict(
                lab.prior, cycles=cycles, reserved=[r["res_mb"] for r in now.values()]
            )
        )
        lab.emit("reserved")
        if len(cycles) == 3:
            lab.emit("three_cycles")
            a, b, c = cycles
            if all(
                c[k] - lab.prior["initial"][k] <= 256
                and c[k] - b[k] <= 128
                and not a[k] < b[k] < c[k]
                for k in now
            ):
                lab.emit("converged")


def extended(lab):
    task = lab.task
    if task in ("GB03", "GB12"):
        return observe_sched(lab)
    if task == "GB15":
        return elastic(lab)
    if lab.stage == "restored" and task not in ("GB11", "GB14"):
        return
    rows = (
        control("get_stats", acl_pools=True) if task == "GB11" else control("get_stats")
    )
    now = {str(r["rank"]): r for r in rows}
    if not now or len(now) != len(rows):
        raise ValueError("ambiguous workers")
    if lab.stage == "arm":
        data = dict(base=now)
        if task in ("GB04", "GB14"):
            data["hashes"] = digest(control("verify_weight_content_digest"))
        if task == "GB11":
            data.update(
                cycles=lab.prior.get("cycles", []),
                initial=lab.prior.get(
                    "initial", {k: r["dev_used_mb"] for k, r in now.items()}
                ),
            )
        return lab.save(**data)
    base = lab.prior["base"]
    if base.keys() != now.keys() or any(
        r["pid"] != base[k]["pid"] for k, r in now.items()
    ):
        raise ValueError("worker changed")
    if task in ("GB04", "GB07"):
        return graph(lab, base, now)
    if task == "GB11":
        return memory_cycle(lab, base, now)
    if task == "GB14":
        capacity = all(
            (r["kv_num_gpu_blocks"] or 0) > 0
            and r["kv_num_gpu_blocks"] == base[k]["kv_num_gpu_blocks"]
            for k, r in now.items()
        )
        sleeping(False)
        if lab.stage == "active":
            if capacity:
                lab.emit("kv_capacity")
            if all(
                [e["event"] for e in events_since(base[k], r)][-2:]
                == ["sleep_enter", "wake_done"]
                and r.get("last_sleep_hbm_mb") is not None
                and r["last_sleep_hbm_mb"] < base[k]["dev_used_mb"] * 0.65
                for k, r in now.items()
            ):
                lab.emit("hbm_ratio")
        elif (
            capacity
            and unchanged(lab, now)
            and all(
                base[k]["dev_used_mb"] * 0.85
                <= r["dev_used_mb"]
                <= base[k]["dev_used_mb"] + 256
                for k, r in now.items()
            )
        ):
            lab.emit("restored")
        return
    transactions(lab, base, now)


def observe(lab):
    if lab.task in EXTENDED:
        return extended(lab)
    if lab.task in ("GB01", "GB02"):
        return scheduler(lab)
    if lab.task == "GB06" and lab.stage != "restored":
        return observe_hits(lab)
    if lab.task == "GB10":
        path = (
            Path(os.environ["HSB_STEP_TRACE_JSON"])
            if os.getenv("HSB_STEP_TRACE_JSON")
            else None
        )
        workers = control("ping")
        if lab.stage == "arm":
            lab.save(
                start_mtime=path.stat().st_mtime_ns if path and path.exists() else None
            )
        if lab.stage != "restored" or not path or not path.exists():
            return
        data = json.loads(path.read_text())
        if data.get("tx_id", lab.op["tx_id"]) != lab.op["tx_id"] or (
            "tx_id" not in data
            and path.stat().st_mtime_ns == lab.prior.get("start_mtime")
        ):
            return
        changes = step_deltas(data)
        lab.save(delta_ms=changes)
        if set(changes) != {w.get("rank", 0) for w in workers}:
            return
        diag = data.get("apply_diag", [])
        if data.get("recapture") is True or (
            len(diag) == len(changes)
            and all(r.get("recaptured_graphs", 0) > 0 for r in diag)
        ):
            lab.emit("recapture")
        for rank in changes:
            lab.emit("hit896", rank)
            lab.emit("hit900", rank)
        lab.emit("within20ms" if max(changes.values()) <= 20 else "step_regression")


if __name__ == "__main__":
    observe(Lab())
