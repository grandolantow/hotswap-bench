"""Offline verifier. No adapters, processes, servers or cached verdicts."""

import re
from collections import defaultdict
from . import gates, observer, spec
from .identity import gen_tuple
from pathlib import Path

from .evidence import INDEX, anchor
from .scoring import score
from .spec import compatible, scoring_version, dump, loads, read, require, sha
from .transport import decode, extract_cached_tokens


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


def _check_cache(events, fenced):
    sequence = []
    rows = defaultdict(list)
    flushes = []
    pending = None
    nonces = set()
    head = "Base"
    last = 0
    source = None
    waiting = False
    for e, p in events:
        k = e["event"]
        if k not in (
            "cache_observation",
            "cache_flush",
            "request",
            "submit",
            "receipt",
        ):
            continue
        require(
            pending is None or k == "cache_observation", "missing cache observation"
        )
        if k == "submit":
            sequence.append("submit." + p["phase"])
            waiting = True
        elif k == "receipt":
            waiting = False
            try:
                head = loads(p)["version"]
            except (TypeError, ValueError, KeyError):
                require(fenced, "invalid receipt")
        elif k == "request":
            phase = p["phase"]
            require(
                not waiting and p["sent_ns"] >= last and p["expected_version"] == head,
                "cache request window",
            )
            sequence.append(phase)
            rows[phase].append(p)
            pending = p
        else:
            require(
                e["source"] in ("judge", "independent_device_observer") and not e["tx"],
                "cache source",
            )
            source = source or e["source"]
            require(source == e["source"], "mixed cache source")
            if k == "cache_flush":
                require(
                    set(p)
                    == {
                        "phase",
                        "index",
                        "nonce",
                        "status",
                        "before_epoch",
                        "after_epoch",
                    }
                    and type(p["nonce"]) is str
                    and p["nonce"]
                    and p["nonce"] not in nonces
                    and p["status"] in ("ok", "unsupported", "error"),
                    "cache flush",
                )
                nonces.add(p["nonce"])
                i = len(flushes)
                require(
                    (
                        i < 8
                        and p["phase"] == "cache_miss_0"
                        and type(p["index"]) is int
                        and p["index"] == i
                    )
                    or (i == 8 and p["phase"] == "cache_shared" and p["index"] is None),
                    "cache flush order",
                )
                for key in ("before_epoch", "after_epoch"):
                    require(
                        p[key] is None or type(p[key]) is int and p[key] >= 0,
                        "cache epoch",
                    )
                if p["status"] == "ok" and None not in (
                    p["before_epoch"],
                    p["after_epoch"],
                ):
                    require(p["before_epoch"] < p["after_epoch"], "stale flush")
                require(
                    p["status"] == "ok"
                    or (not i and p["status"] == "unsupported")
                    or fenced,
                    "cache flush failed",
                )
                sequence.append("flush")
                flushes.append(p)
            else:
                require(
                    pending is not None
                    and set(p)
                    == {
                        "phase",
                        "index",
                        "request_id",
                        "input_sha256",
                        "source_kind",
                        "enabled",
                        "cache_epoch",
                        "cached_tokens",
                        "hits_delta",
                    },
                    "orphan cache observation",
                )
                phase = pending["phase"]
                require(
                    p["request_id"] == pending["request_id"]
                    and p["phase"] == phase
                    and p["input_sha256"] == sha(pending["input"])
                    and type(p["index"]) is int
                    and p["index"] == len(rows[phase]) - 1,
                    "cache binding",
                )
                for key in ("cache_epoch", "hits_delta", "cached_tokens"):
                    require(
                        p[key] is None or type(p[key]) is int and p[key] >= 0,
                        "cache counter",
                    )
                count = p["cached_tokens"]
                require(
                    (count or 0) <= len(pending["input"]["prompt"])
                    and (p["enabled"] is None or type(p["enabled"]) is bool)
                    and (p["enabled"] is not False or not (count or p["hits_delta"])),
                    "cache evidence",
                )
                if source == "judge":
                    require(
                        p["source_kind"]
                        in (
                            ("unavailable",)
                            if count is None
                            else ("mock", "engine_response")
                        )
                        and count == pending["cached_tokens"]
                        and p["hits_delta"] is p["enabled"] is p["cache_epoch"] is None,
                        "cache response mismatch",
                    )
                else:
                    require(p["source_kind"] == "observer", "cache observer source")
                if (
                    phase == "cache_miss_0"
                    or phase == "cache_shared"
                    and p["index"] == 0
                ):
                    require(
                        flushes and not (count or p["hits_delta"]),
                        "unconfirmed cache flush",
                    )
                    epoch = flushes[-1]["after_epoch"]
                    if epoch is not None and p["cache_epoch"] is not None:
                        require(epoch == p["cache_epoch"], "cache epoch mismatch")
                pending["cache_observation"] = p
                pending = None
        last = e["mono_ns"]
    expected = ["warmup"] + ["base"] * 8 + ["base_repeat"] * 8
    if flushes and flushes[0]["status"] == "unsupported":
        expected += ["flush"]
    else:
        expected += (
            ["flush", "cache_miss_0", "cache_hit_0"] * 8
            + ["flush"]
            + ["cache_shared"] * 8
        )
    for phase in (
        "A",
        "A_repeat",
        "restoreA",
        "restoreA_repeat",
        "D_base",
        "D_base_repeat",
        "D",
        "final",
    ):
        if phase in ("A", "restoreA", "D", "final"):
            expected.append("submit." + phase)
        expected += [phase] * 8
    require(
        sequence == (expected[: len(sequence)] if fenced else expected)
        and (fenced or not pending),
        "cache protocol",
    )
    for phase, batch in list(rows.items()):
        ref = rows["D_base" if phase.startswith("D") or phase == "final" else "base"]
        if fenced and not ref:
            continue
        require(
            all(
                i < len(ref) and r["input"] == ref[i]["input"]
                for i, r in enumerate(batch)
            ),
            "cache input drift",
        )


def _check_candidate(events, batches, fenced):
    checked = alarm = ready = begin = final = None
    operation = receipt = None
    sealed = set()
    restored = None
    start = None
    ended = False
    step = []
    for e, p in events:
        k, now = e["event"], e["mono_ns"]
        if k == "sample" and p.get("phase") == "identity_seal":
            sealed = {gen_tuple(m) for m in p["members"]}
        if k == "checked" and p == "restoreA":
            restored = now
        if k == "submit":
            if p["phase"] == "A":
                start = now
                operation = p["operation"]
            if p["phase"] == "restoreA":
                require(alarm is not None, "missing alarm")
        if k == "receipt" and operation and e["tx"] == operation["tx_id"]:
            try:
                answer = loads(p)
                if (
                    answer["status"] in ("ready", "applied")
                    and answer["version"] == "A"
                ):
                    receipt = now
            except (KeyError, TypeError, ValueError):
                require(fenced, "bad candidate receipt")
        if k == "checked" and p == "A":
            require(checked is None and alarm is None, "candidate check")
            checked = now
        if k == "checked" and p == "final":
            final = now
        if k == "slo_alarm":
            require(
                checked is not None and alarm is None and p.get("active") is True,
                "alarm order",
            )
            alarm = now
        if k.startswith("cold_candidate_"):
            require(
                operation and final and e["source"] == "judge", "cold candidate order"
            )
            binding = dict(
                version="A",
                purpose="candidate_delivery",
                apply_tx=operation["tx_id"],
                candidate_digest=operation["candidate_digest"],
            )
            if k == "cold_candidate_begin":
                require(not begin and p == binding, "cold candidate begin")
                begin = now
            elif k == "cold_candidate_ready":
                require(
                    begin
                    and not ready
                    and p == dict(binding, root_generation=p.get("root_generation"))
                    and isinstance(p["root_generation"], list)
                    and len(p["root_generation"]) == 4
                    and tuple(p["root_generation"]) not in sealed,
                    "cold candidate ready",
                )
                ready = now
            else:
                require(
                    k == "cold_candidate_end" and ready and not ended and p == binding,
                    "cold candidate end",
                )
                ended = True
        if k == "request" and "." not in p["phase"]:
            require(
                p["phase"]
                in ("warmup", "base", "A", "restoreA", "D_base", "D", "final"),
                "candidate phase",
            )
        if k == "request" and "." in p["phase"]:
            label = p["phase"].split(".")[0]
            if label == "active":
                require(
                    checked
                    and receipt
                    and not alarm
                    and receipt <= checked <= p["sent_ns"] <= p["done_ns"] <= now
                    and p["expected_version"] == "A",
                    "active window",
                )
            elif label == "cold_candidate":
                require(
                    ready
                    and not ended
                    and ready <= p["sent_ns"]
                    and p["expected_version"] == "A",
                    "cold candidate window",
                )
            else:
                require(
                    not begin
                    and p["expected_version"] == "Base"
                    and (
                        (label in ("before", "sham_before", "sham_after") and not start)
                        or (label == "after" and restored and restored <= p["sent_ns"])
                        or (label == "cold" and final and final <= p["sent_ns"])
                    ),
                    "base performance window",
                )
            if not step or p["phase"] != step[-1]:
                step.append(p["phase"])
    labels = (
        ["sham_before", "sham_after", "before"]
        + (["active"] if receipt else [])
        + ["after"]
    )
    if any(key.startswith("cold.") for key in batches):
        labels.append("cold")
    if begin:
        labels.append("cold_candidate")
    expected = [
        f"{label}{suffix}.{i}.{n}"
        for label in labels
        for i in range(-1, 3)
        for n in (1, 96)
        for suffix in ("", ".c1")
    ]
    require(
        step == (expected[: len(step)] if fenced else expected),
        "incomplete performance grid",
    )
    if not fenced:
        require(not begin or ended, "incomplete cold candidate")
        require(
            all(len(batches[key]) == (1 if ".c1." in key else 8) for key in step),
            "incomplete performance cell",
        )


def check_v3(task, work, events, *, v30=False, version=None):
    v32 = version == "3.2"
    fenced = any(e["event"] == "fenced" for e, p in events)
    template = work[task["workload"]]
    batches = defaultdict(list)
    starts, ends, times = {}, {}, {}
    current = None
    checkpoints = []
    boot = warm = seal = cold = None
    request_windows = {}
    challenge_ids = set()
    phases = set()
    sealed = {}
    kill_target = None
    for e, p in events:
        k, tx, now = e["event"], e["tx"], e["mono_ns"]
        if k.startswith(("cache_", "cold_candidate_")):
            require(
                v32
                and task["id"] == ("BB06" if k.startswith("cache_") else "BB08")
                and k
                in (
                    "cache_observation",
                    "cache_flush",
                    "cold_candidate_begin",
                    "cold_candidate_ready",
                    "cold_candidate_end",
                ),
                "unexpected control",
            )
        if v32 and k in (
            "request",
            "submit",
            "receipt",
            "sample",
            "checked",
            "slo_alarm",
            "kill",
            "kill_target",
        ):
            require(e["source"] == "judge", "judge evidence source")
        if v32 and k == "sample" and "error" not in p:
            require(events[0][0]["mono_ns"] <= p["sample_ns"] <= now, "sample timing")
        if k == "sample" and p.get("phase") == "boot":
            boot = now
        if k == "request":
            if v32 and p["phase"] != "warmup":
                require(seal and seal <= p["sent_ns"], "request before seal")
            require(events[0][0]["mono_ns"] <= p["sent_ns"], "request outside trial")
            if p["phase"] == "warmup":
                require(
                    boot is not None and warm is None and not starts, "warmup order"
                )
                warm = now
            request_windows[p["request_id"]] = (p["phase"], p["sent_ns"], p["done_ns"])
        if k == "sample" and p.get("phase") == "identity_seal":
            if v32:
                require(
                    warm is not None
                    and warm <= p["sample_ns"] <= now
                    and (
                        not p.get("observer_capabilities", {}).get("proc")
                        or warm <= (p.get("discovery_ns") or 0) <= p["sample_ns"]
                    ),
                    "stale identity seal",
                )
            require(
                warm is not None
                and seal is None
                and not starts
                and (
                    v32
                    or not p.get("observer_capabilities", {}).get("proc")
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
            if v32:
                sealed = {gen_tuple(m): m for m in p["members"]}
        if v32 and k == "kill_target":
            require(
                task["id"] == "DR01"
                and kill_target is None
                and set(p) == {"generation", "root_generation", "device_ids"},
                "kill target",
            )
            gen, root = tuple(p["generation"]), tuple(p["root_generation"])
            require(
                gen in sealed
                and root in sealed
                and gen != root
                and p["device_ids"]
                and p["device_ids"] == sealed[gen].get("device_ownership")
                and not sealed[gen].get("listener_owner"),
                "unsealed worker",
            )
            kill_target = gen[2]
        if v32 and k == "kill":
            require(
                task["id"] == "DR01"
                and seal
                and (
                    kill_target == p
                    or (
                        kill_target is None
                        and any(g[2] == p and g[0] is None for g in sealed)
                    )
                ),
                "kill binding",
            )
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
            if v32:
                require(current is None or current in ends, "overlapping transaction")
            if v32 or task.get("identity") == "resident":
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
    if v32 and task["id"] == "BB06":
        _check_cache(events, fenced)
    if v32 and task["id"] == "BB08":
        _check_candidate(events, batches, fenced)
    if any(checkpoints):
        require(
            all(type(t) is int and t > 0 for t in checkpoints)
            and all(a < b for a, b in zip(checkpoints, checkpoints[1:])),
            "stale device sample",
        )
    for phase, rows in batches.items():
        require(
            re.fullmatch(
                (
                    r"(before|after|sham_before|sham_after|cold|active|cold_candidate)"
                    if v32 and task["id"] == "BB08"
                    else r"(before|after|sham_before|sham_after|cold)"
                )
                + r"(\.c1)?\.(-1|[012])\.(1|96)",
                phase,
            ),
            "unexpected performance phase",
        )
        expected = [
            dict(r, max_tokens=int(phase.split(".")[-1]))
            for r in (template[:1] if ".c1." in phase else template)
        ]
        if v32 and task["id"] == "BB08" and not fenced:
            require(
                sorted(sha(r["input"]) for r in rows) == sorted(map(sha, expected)),
                "performance workload multiset",
            )
        if all(r["status"] == "ok" for r in rows) and not (
            v32 and fenced and len(rows) < len(expected)
        ):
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
    if version == "3.2":
        spec.validate_target(m["target"]["value"])
        spec.validate_submission(m["submission"]["value"])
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
            if version == "3.2" and current == "BB06":
                p["cached_tokens"] = extract_cached_tokens(
                    raw,
                    p["input"]["stream"],
                    m["target"]["value"]["profile"] == "resident_serial",
                )
        if current:
            groups[current].append((e, p))
        if kind == "finish":
            require(current == p)
            check_inputs(tasks[current], work, groups[current])
            if strict:
                check_v3(
                    tasks[current],
                    work,
                    groups[current],
                    v30=version == "3.0",
                    version=version,
                )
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
