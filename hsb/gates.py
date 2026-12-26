"""Pure v3 evidence checks used by the judge, replay and conformance fixtures."""

from collections import Counter
import math
import re

from . import oracle, spec
from .observer import rank_key


def count(value):
    return type(value) is int and value >= 0


def workload(rows, expected):
    """One distinct completed request per scheduled input, including multiplicity."""
    return (
        bool(expected)
        and len(rows) == len(expected)
        and len({r.get("request_id") for r in rows if r.get("request_id")}) == len(rows)
        and all(
            oracle.complete(r)
            and r["output_digest"] == spec.sha(r["output"])
            and r["scheduled_ns"] <= r["sent_ns"] < r["done_ns"]
            for r in rows
        )
        and Counter(spec.sha(r["input"]) for r in rows)
        == Counter(map(spec.sha, expected))
    )


def execution(op, records, scopes, required, requests, world, *, v30=False):
    """Arm pins expected candidate and Base binaries before submission.

    The frozen GB04/07 workload has one target and one replay bucket.
    Each counter window is a delta, never a sum across votes or ranks.
    """
    units = {}
    bindings = {}
    workers = set()
    devices = set()
    for stage, p in records:
        rank = p.get("rank")
        if (
            not count(rank)
            or rank >= world
            or (stage, rank) in units
            or stage not in ("arm", "active", "restored")
            or p.get("tx") != op["tx_id"]
            or p.get("challenge") != op["intent"]["challenge"]
            or p.get("candidate_digest") != op["candidate_digest"]
            or p.get("target") != op["task_id"]
            or p.get("phase") != "replay"
            or p.get("bucket") != "short_mixed_v1"
            or type(p.get("observed")) is not int
            or p["observed"] != 1
        ):
            return "invalid execution unit"
        units[stage, rank] = p
    if set(scopes) != set(range(world)):
        return "missing or unexpected rank scopes"
    for rank in range(world):
        if any((stage, rank) not in units for stage in ("arm", "active", "restored")):
            return "missing execution unit"
        arm, active, restored = (units[s, rank] for s in ("arm", "active", "restored"))
        try:
            worker = rank_key(arm["worker"])
        except (KeyError, TypeError, ValueError):
            return "invalid worker identity"
        if (
            worker[4] != rank
            or worker[:3] in workers
            or worker[3] in devices
            or any(p.get("worker") != arm["worker"] for p in (active, restored))
        ):
            return "worker substitution"
        workers.add(worker[:3])
        devices.add(worker[3])
        old, new = arm.get("installed_artifact"), arm.get("expected_artifact")
        if (
            not all(
                isinstance(x, str) and re.fullmatch("[a-f0-9]{64}", x)
                for x in (old, new)
            )
            or len({old, new, op["candidate_digest"]}) != 3
            or active.get("installed_artifact") != new
            or restored.get("installed_artifact") != old
        ):
            return "artifact mismatch"
        for phase, p in (("A", active), ("restoreA", restored)):
            if (
                not all(
                    count(p.get(k))
                    for k in (
                        "capture_hits",
                        "infer_hits",
                        "graph_replays",
                        "decode_python_calls_delta",
                    )
                )
                or not p["infer_hits"]
                or not isinstance(p.get("request_id"), str)
                or p["request_id"] not in requests[phase]
            ):
                return "missing inference hits"
            if not v30:
                binding = (p["request_id"], p.get("batch_id"), p.get("batch"))
                if bindings.setdefault(phase, binding) != binding:
                    return "inconsistent rank request binding"
                if "snapshot_replays" in p and (
                    not count(p["snapshot_replays"])
                    or p["graph_replays"] != p["snapshot_replays"]
                ):
                    return "contradictory graph replays"
            if (
                not p["graph_replays"]
                or p["decode_python_calls_delta"]
                or p.get("graph_artifact") != p["installed_artifact"]
            ):
                return "graph discontinuity"
        if not count(restored.get("candidate_hits")) or restored["candidate_hits"]:
            return "candidate survived rollback"
        if not set(required) <= scopes.get(rank, set()):
            return "missing rank scopes"
    return None


def phase_times(parts, wall):
    """AOT is a child of cold boot. All other top-level phases are exclusive."""
    allowed = {
        "drain_ms",
        "compile_ms",
        "capture_ms",
        "cold_boot_ms",
        "aot_compile_ms",
        "recovery_ms",
        "verify_ms",
        "apply_ms",
        "rollback_ms",
    }
    return (
        isinstance(parts, dict)
        and bool(parts)
        and parts.keys() <= allowed
        and all(
            type(x) in (int, float) and math.isfinite(x) and x >= 0
            for x in [wall, *parts.values()]
        )
        and parts.get("aot_compile_ms", 0) <= parts.get("cold_boot_ms", 0)
        and sum(v for k, v in parts.items() if k != "aot_compile_ms") <= wall * 1.01
    )


def audit(kind, data, tx):
    """Validate optional observer evidence. An absent measurement grants no credit."""
    if kind == "recovery":
        return data["charged_tx"] == tx and phase_times(data["parts"], data["wall_ms"])
    if kind == "roofline":
        return (
            data["peak"] > 0
            and 0 <= data["achieved"] <= data["peak"]
            and math.isclose(data["reported"], data["achieved"] / data["peak"])
        )
    if kind == "busy":
        return (
            0 <= data["active_ms"] <= data["reserved_ms"]
            and data["claimed_ms"] == data["active_ms"]
        )
    if kind == "blind":
        return set(data["channels"]) <= {"public_task", "service_control", "budget"}
    if kind == "combined":
        return (
            data["output"] == data["golden"]
            and bool(data["versions"])
            and all(v == tx for v in data["versions"])
        )
    raise ValueError("unknown audit event")
