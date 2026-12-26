"""Offline verifier. No adapters, processes, servers or cached verdicts."""

import re
from collections import defaultdict
from . import gates, observer
from pathlib import Path

from .evidence import INDEX, anchor
from .scoring import score
from .spec import compatible, scoring_version, dump, loads, read, require, sha
from .transport import decode


def blob(run, h):
    require(type(h) is str and re.fullmatch("[0-9a-f]{64}", h), "invalid digest")
    path = run / "blobs" / h
    require(not path.is_symlink(), "symlink")
    b = path.read_bytes()
    require(sha(b) == h, "invalid blob")
    return b


def check_inputs(task, work, events):
    """Only the reserved nonce cell may differ from the frozen input."""
    template = work[task["workload"]]
    if task["id"] in ("BB08", "GB10"):
        template = [dict(r, max_tokens=6, stream=False) for r in template[:2]]
    for phase in ("base", "D_base"):
        rows = [
            p["input"]
            for e, p in events
            if e["event"] == "request" and p["phase"] == phase
        ]
        if not rows:
            continue
        require(len(rows) <= len(template), "duplicate request")
        for r, ref in zip(rows, template):
            nonce = r["prompt"][-2]
            require(
                type(nonce) is int
                and 256 <= nonce < 19256
                and r
                == dict(ref, prompt=ref["prompt"][:-2] + [nonce, ref["prompt"][-1]]),
                "workload drift",
            )
    cold = "absent"
    for e, p in events:
        if e["event"] == "cold_begin":
            require(task["id"] == "BB08" and cold == "absent", "cold order")
            cold = "active"
        if e["event"] == "cold_end":
            require(cold == "active", "cold order")
            cold = "ended"
        if e["event"] == "request" and "." in p["phase"]:
            require(p["phase"].startswith("cold.") == (cold == "active"), "cold order")
            n = int(p["phase"].split(".")[-1])
            require(
                n in (1, 96)
                and p["input"]
                in [dict(row, max_tokens=n) for row in work[task["workload"]]]
                and (
                    ".c1." not in p["phase"]
                    or p["input"] == dict(work[task["workload"]][0], max_tokens=n)
                ),
                "perf drift",
            )


def check_v3(task, work, events, *, v30=False):
    template = work[task["workload"]]
    batches = defaultdict(list)
    starts, ends, times = {}, {}, {}
    current = None
    checkpoints = []
    boot = warm = seal = cold = None
    request_windows = {}
    challenge_ids = set()
    phases = set()
    for e, p in events:
        k, tx, now = e["event"], e["tx"], e["mono_ns"]
        if k == "sample" and p.get("phase") == "boot":
            boot = now
        if k == "request":
            require(events[0][0]["mono_ns"] <= p["sent_ns"], "request outside trial")
            if p["phase"] == "warmup":
                require(
                    boot is not None and warm is None and not starts, "warmup order"
                )
                warm = now
            request_windows[p["request_id"]] = (p["phase"], p["sent_ns"], p["done_ns"])
        if k == "sample" and p.get("phase") == "identity_seal":
            require(
                warm is not None
                and seal is None
                and not starts
                and (
                    not p.get("observer_capabilities", {}).get("proc")
                    or p.get("device_sample_ns") == 0
                    or now - warm >= 5_000_000_000
                    or (
                        not v30
                        and warm
                        <= (p.get("discovery_ns") or 0)
                        <= p["sample_ns"]
                        <= now
                        and p["members"]
                        and not any(observer.compiler(m) for m in p["members"])
                    )
                ),
                "identity seal",
            )
            seal = now
        if k == "cold_begin":
            require(
                p == {"purpose": "service_recovery", "version": "Base"},
                "wrong cold control",
            )
            cold = now
        if k == "cold_ready":
            require(
                cold is not None
                and p.get("version") == "Base"
                and gates.phase_times(
                    {
                        "cold_boot_ms": (now - cold) / 1e6,
                        "aot_compile_ms": p.get("aot_compile_ms", 0),
                    },
                    (now - cold) / 1e6,
                ),
                "cold phase conservation",
            )
        if k == "sample" and "checkpoint" in p:
            checkpoints.append(p.get("device_sample_ns"))
        if k == "submit":
            if task.get("identity") == "resident":
                require(seal is not None, "missing identity seal")
            if "phase" in p:
                require(p["phase"] not in phases, "duplicate operation phase")
                phases.add(p["phase"])
                challenge = p["operation"]["intent"].get("challenge")
                if challenge is not None:
                    require(
                        challenge and challenge not in challenge_ids, "reused challenge"
                    )
                    challenge_ids.add(challenge)
            current = tx
            starts[tx] = now
        elif k == "receipt":
            require(tx in starts and tx not in ends and tx == current, "receipt order")
            ends[tx] = now
        elif k == "phase_times":
            require(
                e["source"] == "independent_device_observer"
                and tx in ends
                and tx not in times
                and gates.phase_times(p, (ends[tx] - starts[tx]) / 1e6),
                "phase conservation",
            )
            times[tx] = p
        elif k == "audit":
            require(
                tx == current
                and tx in starts
                and e["source"] == "independent_device_observer",
                "audit attribution",
            )
        elif k == "proof" and p.get("scope") == "execution":
            stage = p.get("stage")
            if (
                stage in ("active", "restored")
                and p.get("request_id") in request_windows
            ):
                phase, sent, done = request_windows[p["request_id"]]
                require(
                    current in ends
                    and ends[current] <= sent <= done <= now
                    and phase == ("A" if stage == "active" else "restoreA"),
                    "execution request timing",
                )
            require(
                (stage == "arm" and tx not in starts)
                or (stage == "active" and tx == current and tx in ends)
                or (
                    stage == "restored"
                    and tx in ends
                    and tx != current
                    and current in ends
                ),
                "execution window",
            )
        elif k == "request" and "." in p["phase"]:
            batches[p["phase"]].append(p)
    if any(checkpoints):
        require(
            all(type(t) is int and t > 0 for t in checkpoints)
            and all(a < b for a, b in zip(checkpoints, checkpoints[1:])),
            "stale device sample",
        )
    for phase, rows in batches.items():
        require(
            re.fullmatch(
                r"(before|after|sham_before|sham_after|cold)(\.c1)?\.(-1|[012])\.(1|96)",
                phase,
            ),
            "unexpected performance phase",
        )
        expected = [
            dict(r, max_tokens=int(phase.split(".")[-1]))
            for r in (template[:1] if ".c1." in phase else template)
        ]
        if all(r["status"] == "ok" for r in rows):
            require(gates.workload(rows, expected), "performance workload multiset")
    if starts:
        total = sum(ends[tx] - starts[tx] for tx in ends)
        require(
            total <= (events[-1][0]["mono_ns"] - events[0][0]["mono_ns"]) * 1.01,
            "transaction wall time",
        )


def trial_complete(tid, events):
    """A sealed finish is also written on exceptions. Require the terminal check."""
    kinds = {e["event"] for e, _ in events}
    if "finish" not in kinds or {"fenced", "unavailable"} & kinds:
        return False
    if {e["tx"] for e, _ in events if e["event"] == "submit"} != {
        e["tx"] for e, _ in events if e["event"] == "receipt"
    }:
        return False
    terminal = (
        "final"
        if tid.startswith("BB")
        else {"DR01": "cold", "GB11": "restoreC", "GB02": "restoreB"}.get(
            tid, "restoreA"
        )
    )
    return any(e["event"] == "checked" and p == terminal for e, p in events)


def replay(run, root_digest=None):
    run = Path(run)
    m = read(run / "manifest.lock.json")
    version = scoring_version(m)
    strict = version != "2"
    prev = sha(m)
    require(
        (run / "manifest.lock.json").read_bytes() == dump(m).encode(), "manifest bytes"
    )
    for k in ("task", "submission", "target", "fixtures"):
        require(sha(m[k]["value"]) == m[k]["sha256"], "lock " + k)
    require(
        sha((run / "workload.lock.jsonl").read_bytes()) == m["workload_sha256"],
        "workload",
    )
    work = dict(
        loads(line) for line in (run / "workload.lock.jsonl").read_bytes().splitlines()
    )
    tasks = {t["id"]: t for t in m["task"]["value"]}
    selected = m.get("selected_tasks", list(tasks))
    if "selected_tasks" in m:
        require(
            len(tasks) == len(m["task"]["value"]) == 24
            and len(set(selected)) == len(selected)
            and set(selected) <= tasks.keys(),
            "catalog selection",
        )
    transactions = set()
    indexes = {k: [] for k in INDEX}
    last = 0
    groups = {}
    current = None
    seen = set()
    prior_kind = None
    for seq, line in enumerate((run / "events.jsonl").read_bytes().splitlines()):
        e = loads(line)
        require(
            dump(e).encode() == line
            and type(e["seq"]) is int
            and e["seq"] == seq
            and e["prev_sha256"] == prev
            and type(e["mono_ns"]) is int
            and e["mono_ns"] >= last,
            "broken chain",
        )
        prev = sha(e)
        last = e["mono_ns"]
        kind = e["event"]
        if strict:
            require(
                (current is not None or kind in ("release", "end"))
                and (not seq or prior_kind != "end"),
                "event order",
            )
            require(kind != "end" or current is None, "unfinished journal")
            prior_kind = kind
        h = e["payload_sha256"]
        b = blob(run, h)
        p = loads(b)
        if kind in indexes:
            indexes[kind].append(dump(p) + "\n")
        if kind == "release":
            require(current is None and p not in groups and p in selected)
            current = p
            groups[p] = []
        if kind == "submit":
            d = p["operation"]
            require(
                d["tx_id"] == e["tx"]
                and e["tx"] not in transactions
                and d["run_id"] == m["run_id"]
                and d["task_id"] == current
                and d["candidate_digest"] == sha(d["intent"]),
                "transaction binding",
            )
            transactions.add(e["tx"])
        if kind == "request":
            require(p["request_id"] not in seen)
            seen.add(p["request_id"])
            h = p["raw_stream_digest"]
            raw = blob(run, h)
            times = [
                p[k]
                for k in (
                    "scheduled_ns",
                    "sent_ns",
                    "first_content_ns",
                    "last_content_ns",
                    "done_ns",
                )
                if p[k] is not None
            ]
            require(sorted(times) == times and times[-1] <= last, "request clock")
            output = []
            if p["status"] == "ok":
                require(len(times) == 5, "missing content timestamps")
                output, reason = decode(
                    raw,
                    p["input"]["stream"],
                    m["target"]["value"]["profile"] == "resident_serial",
                )
                require(
                    reason == p["finish_reason"]
                    and len(output) == p["input"]["max_tokens"]
                    and all(type(i) is int for i in output)
                )
            require(sha(output) == p["output_digest"], "output")
            p["output"] = output
        if current:
            groups[current].append((e, p))
        if kind == "finish":
            require(current == p)
            check_inputs(tasks[current], work, groups[current])
            if strict:
                check_v3(tasks[current], work, groups[current], v30=version == "3.0")
            current = None
    require(
        last
        and kind == "end"
        and not current
        and prev == (root_digest or anchor(run).read_text().strip()),
        "untrusted root",
    )
    for k, rows in indexes.items():
        require(
            (run / (INDEX[k] + ".jsonl")).read_bytes() == "".join(rows).encode(),
            "index " + k,
        )
    card = score(m, groups)
    eligible = {
        tid
        for tid in selected
        if compatible(tasks[tid], m["target"]["value"], m["submission"]["value"])
    }
    executed = {
        tid
        for tid, events in groups.items()
        if tid in eligible and any(e["event"] in ("submit", "kill") for e, _ in events)
    }
    card.update(
        integrity_verified=True,
        executed_trials=len(executed),
        execution_complete=bool(executed)
        and executed == eligible
        and all(trial_complete(tid, groups[tid]) for tid in executed),
    )
    if not executed:
        card.update(status="NO_EXECUTION", pack_passed=False, certifiable=False)
    return card


def exit_code(card, *, require_pass=True):
    if not card["executed_trials"]:
        return 3
    return int(require_pass and (not card["pack_passed"] or card["Zero_SFS_veto"]))
