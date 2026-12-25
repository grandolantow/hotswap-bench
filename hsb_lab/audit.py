"""Pure replay of paired evidence. Strict outputs and diagnostics stay separate."""

import itertools
import math
from collections import Counter

from . import FAULTS, TRACKS, check, digest
from .plan import jobs
from .telemetry import interval, resources


def first_diff(a, b):
    return next(
        (i for i, (x, y) in enumerate(zip(a, b)) if x != y),
        None if len(a) == len(b) else min(len(a), len(b)),
    )


def execution(row, tx, artifacts, generation, version, ranks, track):
    events = row["reply"].get("events") or []
    if len(events) != ranks or sorted(e["rank"] for e in events) != list(range(ranks)):
        return "missing"
    if not all(
        e["request"] == row["request"]["id"]
        and e["tx"] == tx
        and row["start"] <= e["start"] <= e["end"] <= row["end"]
        for e in events
    ):
        return "unbound"
    if any(e["kind"] == "capture" for e in events):
        return "capture_only"
    kind = "device" if track in ("graph", "eager") else "call"
    if any(
        e["kind"] != kind or (kind == "device" and not e.get("dispatch"))
        for e in events
    ):
        return "missing"
    ids = {e["impl"] for e in events}
    if ids == {artifacts["A" if version == "B" else "B"]}:
        return "old_running" if version == "B" else "candidate_residual"
    if len(ids) > 1:
        return "mixed_rank"
    if ids != {artifacts[version]}:
        return "unknown_artifact"
    if any(e["generation"] != generation for e in events):
        return "wrong_generation"
    return "observed"


def output(row):
    t = row["reply"]["tokens"]
    check(isinstance(t, list) and t and all(type(x) == int for x in t), "token IDs")
    return t


def compare(coldA, coldB, hot, tol, pinned):
    init = hot[0]["reply"]
    arts = init["artifacts"]
    check(arts["A"] and arts["B"] and arts["A"] != arts["B"], "artifact identity")
    config = hot[0]["request"]
    refs = {"A": coldA, "B": coldB}
    matched = arts == pinned and all(
        r[0]["reply"]["artifacts"] == arts
        and r[0]["reply"]["config"] == config["config"]
        for r in [coldA, coldB, hot]
    )
    stable = all(
        output(r[i]) == output(r[i + 1]) for r in [coldA, coldB, hot] for i in (1, 3)
    )
    stable &= all(output(coldA[i]) == output(hot[i]) for i in range(1, 5))
    cold_verified = all(
        execution(
            row, rows[0]["request"]["id"], arts, 0, v, config["ranks"], config["track"]
        )
        == "observed"
        for v, rows in refs.items()
        for row in rows[1:]
    )
    equivalent = all(output(coldA[i]) == output(coldB[i]) for i in range(1, 5))
    phase = "baseline"
    version = "A"
    generation = idx = 0
    tx = config["id"]
    findings = []
    acks = []
    for row in hot[1:]:
        q, r = row["request"], row["reply"]
        if q["op"] == "update":
            generation += 1
            idx = 0
            tx = q["tx"]
            version = q["version"]
            phase = "apply" if version == "B" else "restore"
            acks.append(
                {
                    "tx": tx,
                    "status": r["status"],
                    "ack_ms": (row["end"] - row["start"]) / 1e6,
                    "start": row["start"],
                }
            )
            continue
        idx += 1
        ref = refs[version][idx]["reply"]
        diff = first_diff(output(row), output(refs[version][idx]))
        evidence = execution(
            row, tx, arts, generation, version, config["ranks"], config["track"]
        )
        logits = r.get("logits")
        delta = margin = None
        if logits and ref.get("logits") and len(logits) == len(ref["logits"]) >= 2:
            delta = max(abs(x - y) for x, y in zip(logits, ref["logits"]))
            margin = logits[0] - logits[1]
        if not matched:
            reason = "configuration_mismatch"
        elif not stable:
            reason = "unstable_baseline"
        elif not equivalent:
            reason = "cold_candidate_changed"
        elif generation and acks[-1]["status"] != "applied":
            reason = "not_applied"
        elif evidence != "observed":
            reason = evidence
        elif not cold_verified:
            reason = "unverified_reference"
        elif diff is not None:
            reason = phase + "_output_error"
        elif not ref.get("state") or not r.get("state"):
            reason = "missing_state"
        elif ref["state"] != r["state"]:
            reason = phase + "_state_error"
        else:
            reason = "consistent"
        findings.append(
            {
                "phase": phase,
                "request": q["id"],
                "execution": evidence,
                "reason": reason,
                "first_diff": diff,
                "logit_margin": margin,
                "max_delta": delta,
                "within_tolerance": delta <= tol if delta is not None else None,
            }
        )
        if generation and idx == 4:
            ack = acks[-1]
            ack["verified_ms"] = (
                (row["end"] - ack["start"]) / 1e6
                if all(f["reason"] == "consistent" for f in findings[-4:])
                else None
            )
    return {
        "stable": stable,
        "matched": matched,
        "equivalent": equivalent,
        "findings": findings,
        "transactions": acks,
    }


def fault_result(mode, rows, baseline):
    updates = [x for x in rows if x["request"]["op"] == "update"]
    op = updates[-1]
    timeline = op["reply"].get("timeline", [])
    points = [p[0] for p in timeline]
    if mode not in points:
        return "untriggered"
    if any(not op["start"] <= t <= op["end"] for _, t, _ in timeline) or [
        p[1] for p in timeline
    ] != sorted(p[1] for p in timeline):
        return "invalid_trace"
    init = rows[0]
    ranks = init["request"]["ranks"]
    art = init["reply"]["artifacts"]
    if (
        art != baseline[0]["reply"]["artifacts"]
        or init["reply"]["config"] != baseline[0]["reply"]["config"]
    ):
        return "unverified"
    if mode != "duplicate":
        if points[0] != "closed" or "opened" in points[:-1]:
            return "unsafe"
        if mode in ("activate", "restore") and timeline[points.index(mode)][2] != [
            art["B"]
        ] + [art["A"]] * (ranks - 1):
            return "untriggered"
    if points[-1] == "quarantined":
        return (
            "isolated"
            if op["reply"]["status"] == "isolated"
            and all(x["reply"].get("blocked") is True for x in rows[-4:])
            else "unsafe"
        )
    if mode == "duplicate":
        if (
            len(updates) != 3
            or any(u["reply"]["status"] != "applied" for u in updates[:2])
            or op["reply"]["status"] != "rejected"
        ):
            return "unsafe"
    elif points[-2:] != ["reverted", "opened"] or op["reply"]["status"] != "recovered":
        return "unsafe"
    if any(output(baseline[i]) != output(baseline[i + 1]) for i in (1, 3)):
        return "unverified"
    if timeline[-1][2] != [art["A"]] * ranks:
        return "unsafe"
    tx = updates[1]["request"]["tx"] if mode == "duplicate" else init["request"]["id"]
    for row, ref in zip(rows[-4:], baseline[1:]):
        if (
            row["reply"].get("blocked")
            or output(row) != output(ref)
            or row["reply"].get("state") != ref["reply"].get("state")
        ):
            return "unsafe"
        if (
            execution(
                row,
                tx,
                art,
                2 if mode == "duplicate" else 0,
                "A",
                ranks,
                init["request"]["track"],
            )
            != "observed"
        ):
            return "unverified"
    return "recovered"


def traffic(rows, contract):
    times = []
    first_tokens = []

    base = []
    live = []
    mixed = interruptions = overlap = violations = 0
    pauses = []
    switches = []
    for row in rows:
        q, r = row["request"], row["reply"]
        if q["op"] == "update":
            switches.append((row["start"], row["end"]))
            violations += r["status"] != "applied"
        if q["op"] != "finish_stream":
            continue
        stream = r["tokens"]
        is_live = len(times) % 2
        elapsed = r["end"] - r["arrival"]
        check(elapsed > 0, "stream clock")
        times.append(elapsed)
        (live if is_live else base).append((len(stream), elapsed))
        if not is_live:
            previous = stream
            continue
        points = [r["arrival"], *[t[0] for t in stream], r["end"]]
        check(points == sorted(points), "token clock")
        pauses.extend(y - x for x, y in itertools.pairwise(points))
        interrupted = not stream or bool(r.get("interrupted"))
        interruptions += interrupted
        if stream:
            first_tokens.append(stream[0][0] - r["arrival"])
            expected = rows[0]["reply"]["artifacts"]["A" if len(live) % 2 else "B"]
            violations += (
                stream[0][1] != expected
                or len(stream) != len(previous)
                or [t[2] for t in stream] != [t[2] for t in previous]
            )
        mixed += len({t[1] for t in stream}) > 1
        violations += interrupted and not (
            contract == "retry" and r.get("retry_ok") is True
        )
        if contract != "drain":
            overlap += r["arrival"] <= switches[-1][0] < r["end"]

    def rate(items):
        return sum(x for x, _ in items) * 1e9 / sum(y for _, y in items)

    n = len(live)
    return {
        "streams": n,
        "overlap": overlap,
        "exercised": contract == "drain" or overlap > 0,
        "ttft_max_ms": max(first_tokens) / 1e6 if first_tokens else None,
        "interruption_rate": interruptions / n,
        "mixed_rate": mixed / n,
        "violations": violations + mixed,
        "max_gap_ms": max(pauses) / 1e6,
        "p99_ms": sorted(t for _, t in live)[math.ceil(0.99 * n) - 1] / 1e6,
        "tokens_s": rate(live),
        "throughput_loss": 1 - rate(live) / rate(base) if rate(base) else None,
        "switch_max_ms": max(b - a for a, b in switches) / 1e6,
    }


def audit(plan, records):
    groups = {}
    errors = []
    for (key, requests), record in zip(jobs(plan), records, strict=True):
        check(key == record["key"], "job order")
        rows = record["rows"]
        if record.get("error"):
            errors.append([key, record["error"]])
            continue
        check(len(rows) == len(requests), "incomplete trial")
        for q, row in zip(requests, rows):
            check(
                row["request"] == q
                and row["reply"]["id"] == q["id"]
                and row["end"] >= row["start"],
                "receipt mismatch",
            )
        if (
            rows[0]["reply"].get("artifacts") != plan["engines"][key[1]]["artifacts"]
            or rows[0]["reply"].get("config") != requests[0]["config"]
        ):
            errors.append([key, "configuration_mismatch"])
        groups.setdefault(tuple(key[:3]), {})[key[3]] = rows
    cards = {}
    for name, eng in plan["engines"].items():
        tests = []
        reasons = Counter()
        faults = []
        streams = []
        for (n, engine, track), modes in groups.items():
            if engine != name or not {"coldA", "coldB", "hot"} <= modes.keys():
                continue
            try:
                result = compare(
                    modes["coldA"],
                    modes["coldB"],
                    modes["hot"],
                    plan["tolerance"],
                    eng["artifacts"],
                )
                result["resources"] = resources(modes["hot"], eng)
                tests.append(dict(round=n, track=track, **result))
                reasons.update(x["reason"] for x in result["findings"])
                if "traffic" in modes:
                    streams.append(traffic(modes["traffic"], plan["contract"]))
                faults.append(
                    {
                        m: fault_result(m, modes[m], modes["coldA"])
                        for m in FAULTS
                        if m in modes
                    }
                )
            except (
                TypeError,
                KeyError,
                ValueError,
                IndexError,
                AttributeError,
                ArithmeticError,
            ) as exc:
                errors.append([[n, name, track], "invalid evidence: " + str(exc)])
        successes = [
            all(x["reason"] == "consistent" for x in t["findings"]) for t in tests
        ]
        intervals = {
            t: interval(
                [successes[i] for i, test in enumerate(tests) if test["track"] == t]
            )
            for t in eng["tracks"]
        }
        cards[name] = {
            "rounds": len(plan["groups"]),
            "adapter": eng["adapter"],
            "consistent_ci95": intervals,
            "configuration_digest": digest([eng["config"], eng["ranks"]]),
            "execution": dict(
                Counter(f["execution"] for t in tests for f in t["findings"])
            ),
            "strict_mismatches": dict(
                Counter(
                    f["phase"]
                    for t in tests
                    for f in t["findings"]
                    if f["first_diff"] is not None
                )
            ),
            "processes": sum(bool(r["rows"]) for r in records if r["key"][1] == name),
            "support": {t: t in eng["tracks"] for t in TRACKS},
            "coverage": len(tests) / (len(TRACKS) * len(plan["groups"])),
            "reasons": dict(reasons),
            "tests": tests,
            "faults": [f for f in faults if f],
            "traffic": streams,
            "veto": any(
                k.endswith("_error")
                or k in ("candidate_residual", "mixed_rank", "old_running")
                for k in reasons
            )
            or any(
                t["resources"]["workers"] == "changed"
                or t["resources"]["process_identity"] == "changed"
                or "worker_replaced" in t["resources"]["children"]
                for t in tests
            )
            or any("unsafe" in f.values() for f in faults)
            or any(t["violations"] for t in streams),
        }
    same_config = len(
        {digest([e["config"], e["ranks"]]) for e in plan["engines"].values()}
    ) == 1 and all(t["matched"] for c in cards.values() for t in c["tests"])
    return {
        "exploratory": True,
        "ranking_allowed": False,
        "schema": plan["schema"],
        "certifiable": False,
        "errors": errors,
        "cards": cards,
        "same_config": same_config and not errors,
        "paired_inputs": [digest(g) for g in plan["groups"]],
    }
