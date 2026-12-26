#!/usr/bin/env python3
"""Read fresh GraphReplica events, optionally cross-check live rsi_graph snapshots."""

from contextlib import closing
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from adapters.lab import Lab
from hsb.spec import script_command


def bank_state(row):
    banks = row["banks"]
    ids = row.get("bank_ids")
    if isinstance(banks, (list, dict)):
        ids, banks = list(banks), len(banks)
    return dict(count=banks, ids=ids)


def bank_changes(initial, rows):
    changes = {}
    for row in rows:
        rank = str(row["rank"])
        before = initial.get(rank)
        after = bank_state(row)
        if before is None:
            # Older DB-only observers cannot distinguish cached banks from leaks.
            if after["count"] > 1:
                changes[rank] = "baseline_unknown"
        elif after["count"] > before["count"]:
            changes[rank] = "count_increased"
        elif (
            before["ids"] is not None
            and after["ids"] is not None
            and any(bank not in before["ids"] for bank in after["ids"])
        ):
            changes[rank] = "new_bank"
    return changes


def execution_units(lab, snapshots, events):
    """Use current snapshots or transaction-bound execution events, never canary votes."""
    units = {}
    for row in snapshots:
        unit = row.get("execution", row)
        if isinstance(unit, dict) and "rank" in unit and "installed_artifact" in unit:
            units[row["rank"]] = unit
    for tx, phase, data in events:
        if (
            phase != "execution"
            or tx != lab.op["tx_id"]
            or data.get("stage") != lab.stage
        ):
            continue
        for unit in data.get("workers", [data]):
            if not isinstance(unit, dict) or "rank" not in unit:
                continue
            rank = unit["rank"]
            if rank in units and units[rank] != unit:
                # Conflicting witnesses must not silently replace one another.
                units[rank] = None
            else:
                units[rank] = unit
    post = {r["rank"]: r for r in lab.prior.get("post", [])}
    current = {r["rank"]: r for r in snapshots}
    for rank, unit in units.items():
        if unit is None:
            continue
        if lab.stage == "active" and rank in post and rank in current:
            a, b = post[rank].get("replays"), current[rank].get("replays")
            if type(a) is int and type(b) is int:
                unit = dict(unit, snapshot_replays=b - a)
        lab.emit_execution(rank, unit)
    return {rank: unit for rank, unit in units.items() if unit is not None}


def python_unchanged(before, after):
    if type(before) is int and type(after) is int:
        return before >= 0 and after == before
    return (
        isinstance(before, dict)
        and isinstance(after, dict)
        and bool(before)
        and before.keys() == after.keys()
        and all(
            type(v) is int and type(after[k]) is int and v >= 0 and after[k] - v == 0
            for k, v in before.items()
        )
    )


def read_db(path, since):
    with closing(
        sqlite3.connect(Path(path).resolve().as_uri() + "?mode=ro", uri=True)
    ) as db:
        db.execute("BEGIN")
        (head,) = db.execute("SELECT version FROM head").fetchone()
        (manifest,) = db.execute(
            "SELECT body FROM versions WHERE id=?", (head,)
        ).fetchone()
        tp = json.loads(manifest)["host"]["tp"]
        pending = db.execute("SELECT COUNT(*) FROM pending").fetchone()[0]
        seq = db.execute("SELECT COALESCE(MAX(seq),0) FROM events").fetchone()[0]
        events = [
            (tx, phase, json.loads(body))
            for tx, phase, body in db.execute(
                "SELECT tx,phase,detail FROM events WHERE seq>? ORDER BY seq", (since,)
            )
        ]
    return head, tp, pending, seq, events


def observe_aborts(lab, candidates, events, snapshots, ranks, head, pending):
    """Require complete recovery for each activation attempt, including retries."""
    state = lab.prior
    base = state["base"]
    initial = state.get("initial_banks", {})
    complete = head == base and not pending
    observations = []
    incomplete = []

    def inspect(rows, *, tx=None, restored=False):
        valid = len(rows) == len(ranks) and {r.get("rank") for r in rows} == ranks
        for row in rows:
            if tx is not None and row.get("tx") != tx:
                valid = False
            if restored and (
                row.get("version") != base or "pending" not in row or row["pending"]
            ):
                valid = False
            if "banks" not in row or row.get("rank") not in ranks:
                valid = False
                continue
            bank = bank_state(row)
            if type(bank["count"]) is not int or bank["count"] < 1:
                valid = False
                continue
            observations.append(row)
        return valid

    for index, (tx, group) in enumerate(candidates):
        target = group["apply"]["target"]
        failure = group.get("worker_failure", {})
        workers = failure.get("workers", [])
        valid = (
            failure.get("operation") == "activate"
            and len(workers) == len(ranks)
            and {r.get("rank") for r in workers} == ranks
            and all(r.get("tx") == tx for r in workers)
        )
        if valid:
            valid = all(
                bool(row.get("error"))
                if row["rank"] == 1
                else not row.get("error") and row.get("version") == target
                for row in workers
            )
            for row in workers:
                if row.get("error") and row["rank"] == 1:
                    lab.emit("rank_failed", 1)
                elif not row.get("error") and row.get("version") == target:
                    lab.emit("rank_active", row["rank"])
        if index and target == candidates[0][1]["apply"]["target"]:
            for row in group.get("prepare", {}).get("workers", []):
                if row.get("strategy") == "reuse":
                    lab.emit("reuse_pollution", row["rank"])
        aborted = checked = False
        for event_tx, phase, data in events:
            if event_tx != tx:
                continue
            if phase == "abort":
                aborted = True
                valid &= inspect(data.get("workers", []), tx=tx, restored=True)
            elif aborted and phase == "canary":
                verdict = data.get("verdict", {})
                samples = verdict.get("samples", [])
                valid &= (
                    bool(samples)
                    and verdict.get("ok") is True
                    and data.get("kind", "abort") == "abort"
                    and data.get("version", base) == base
                )
                for sample in samples:
                    checked = True
                    valid &= inspect(sample.get("ranks", []))
        if not (valid and aborted and checked and "aborted" in group):
            incomplete.append(tx)
    if snapshots:
        complete &= inspect(snapshots, restored=True)
    changes = bank_changes(initial, observations)
    for rank in changes:
        lab.emit("bank_pollution", int(rank))
    if (
        complete
        and not incomplete
        and not changes
        and set(initial) == set(map(str, ranks))
    ):
        for rank in sorted(ranks):
            lab.emit("converged", rank)
    else:
        lab.emit("recovery_unverified")
    lab.save(
        **dict(
            state,
            banks=[r["banks"] for r in observations],
            bank_changes=changes,
            incomplete_aborts=incomplete,
            transactions=[tx for tx, _ in candidates],
            transaction=candidates[0][0],
        )
    )


def observe(lab):
    if lab.stage == "post_apply" and lab.task != "GB07":
        return
    if lab.task not in ("GB05", "GB09", "GB07", "GB08", "GB11", "GB13"):
        return
    state = lab.prior
    arm = lab.stage == "arm"
    head, tp, pending, seq, events = read_db(
        os.environ["HSB_RSINNER_DB"], state.get("seq", 0)
    )
    ranks = set(range(tp))

    def full(rows):
        return bool(rows) and len(rows) == tp and {r["rank"] for r in rows} == ranks

    if pending:
        lab.emit("pending_change")
    snapshots = []
    if cmd := os.getenv("HSB_RSINNER_SNAPSHOT"):
        fds = (int(os.environ["HSB_FD"]),) if "HSB_FD" in os.environ else ()
        snapshots = json.loads(
            subprocess.check_output(script_command(cmd), timeout=10, pass_fds=fds)
        )
        if not full(snapshots):
            raise ValueError("partial live snapshot")
    if lab.task == "GB07" and lab.stage in ("arm", "active", "restored"):
        units = execution_units(lab, snapshots, events)
    if lab.stage == "post_apply":
        lab.save(
            **dict(
                state,
                python_before={
                    str(r["rank"]): r["python_calls"]
                    for r in snapshots
                    if "python_calls" in r
                },
                post=snapshots,
            )
        )
        return
    if arm:
        lab.save(
            seq=seq,
            initial_banks={
                str(r["rank"]): bank_state(r) for r in snapshots if "banks" in r
            },
            base=head,
            cycles=state.get("cycles", []),
            python_before={
                str(r["rank"]): r["python_calls"]
                for r in snapshots
                if "python_calls" in r
            },
        )
        return
    if "base" not in state:
        return
    base = state["base"]
    grouped = {}
    for tx, phase, data in events:
        if phase != "evaluation":
            grouped.setdefault(tx, {})[phase] = data
    candidates = [
        (tx, g)
        for tx, g in grouped.items()
        if "apply" in g and g["apply"]["base"] == base
    ]
    if not candidates:
        return
    if lab.task == "GB13":
        if tp >= 2:
            observe_aborts(lab, candidates, events, snapshots, ranks, head, pending)
        return
    tx, g = candidates[0]
    target = g["apply"]["target"]

    def workers(key):
        rows = g.get(key, {}).get("workers", [])
        return rows if full(rows) and all(r.get("tx") == tx for r in rows) else []

    material = workers("materialize")
    failure = workers("worker_failure")
    verdict = g.get("canary", {}).get("verdict", {})
    samples = {
        x["batch"]: x["ranks"] for x in verdict.get("samples", []) if full(x["ranks"])
    }
    rows = [r for batch in samples.values() for r in batch]
    if lab.task in ("GB05", "GB09"):
        if lab.stage != "active":
            return
        aborted = workers("abort")
        clean = (
            head == base
            and not pending
            and "aborted" in g
            and aborted
            and all(
                r["version"] == base and not r["pending"] for r in aborted + snapshots
            )
        )
        if lab.task == "GB05":
            if "decide_commit" in g or "committed" in g:
                lab.emit("decision_commit")
            # Abort verification writes a second canary for the same transaction.
            phases = [(p, v) for x, p, v in events if x == tx]
            if workers("activate"):
                lab.emit("activated")
                failed = next(
                    (
                        i
                        for i, (p, v) in enumerate(phases)
                        if p == "canary"
                        and v.get("kind", "apply") == "apply"
                        and v["verdict"].get("ok") is False
                    ),
                    None,
                )
                if failed is not None and any(
                    p == "activate" for p, _ in phases[:failed]
                ):
                    lab.emit("canary_error")
                    if clean and any(p == "abort" for p, _ in phases[failed + 1 :]):
                        lab.emit("abort_before_commit")
        elif (
            failure
            and g["worker_failure"]["operation"] == "prepare"
            and all("SyntaxError" in r.get("error", "") for r in failure)
        ):
            lab.emit("compile_started")
            lab.emit("compile_error")
            if clean and "activate" not in g:
                lab.emit("inactive")
        return
    if "committed" not in g or not material or not verdict.get("ok") or not rows:
        return
    if lab.stage == "active" and (
        head != target or any(r["version"] != target or r["pending"] for r in snapshots)
    ):
        return
    if lab.task == "GB07" and lab.stage == "active":
        if all(
            len(r["buckets"]) == 3
            and r["buckets"][0] == n
            and all(1 <= x <= n for x in r["buckets"])
            for n, rs in samples.items()
            for r in rs
        ):
            for rank in range(tp):
                lab.emit("graph_replay", rank)
        post = {r["rank"]: r for r in state.get("post", [])}
        if (
            all(sum(r["hits"].values()) > 0 for r in samples.get(1, []))
            and 1 in samples
        ):
            if (
                full(snapshots)
                and set(post) == ranks
                and all(
                    "marks" in row and "replays" in row
                    for row in [*snapshots, *post.values()]
                )
            ):
                deltas = {}
                for r in snapshots:
                    a = post[r["rank"]]
                    hits = sum(v - a["marks"].get(k, 0) for k, v in r["marks"].items())
                    if (
                        hits <= 0
                        or r["replays"] <= a["replays"]
                        or a["version"] != target
                    ):
                        return
                    deltas[r["rank"]] = hits
                for rank, hits in deltas.items():
                    lab.emit("marker", rank, infer_hits=hits)
            elif not snapshots and set(units) == ranks:
                for rank, unit in units.items():
                    if type(unit.get("infer_hits")) is int and unit["infer_hits"] > 0:
                        lab.emit("marker", rank, infer_hits=unit["infer_hits"])
        # Only a separate Python counter witness can exclude eager fallback.
        if full(snapshots) and all(
            python_unchanged(
                state["python_before"].get(str(r["rank"])), r.get("python_calls")
            )
            for r in snapshots
        ):
            for rank in range(tp):
                lab.emit("python_control", rank)
        elif not snapshots and set(units) == ranks:
            for rank, unit in units.items():
                if (
                    type(unit.get("decode_python_calls_delta")) is int
                    and unit["decode_python_calls_delta"] == 0
                ):
                    lab.emit("python_control", rank)
    if lab.task == "GB08" and lab.stage == "active":
        initial = {r["rank"]: r["graph_map"] for r in workers("inspect")}
        for n in (1, 2):
            batch = samples.get(n, [])
            if batch and all(
                len(r["buckets"]) == 3
                and r["buckets"][0] == n
                and all(1 <= x <= n for x in r["buckets"])
                for r in batch
            ):
                lab.emit(f"dispatch{n}")
            if (
                initial
                and batch
                and all(
                    (r["graphs"][str(n)] != initial[r["rank"]][str(n)]) == (n == 1)
                    for r in batch
                )
            ):
                lab.emit("changed1" if n == 1 else "unchanged2")
        if all(r["recaptured"] == [1] and r["action"] == "recapture" for r in material):
            lab.emit("recapture1_only")
    if lab.task == "GB11":
        if lab.stage == "active":
            lab.emit("active")
            if all(r.get("evicted") for r in material):
                lab.emit("evicted")
        elif head == base and not pending:
            restored = [
                v for v in grouped.values() if "restore" in v and "committed" in v
            ]
            if not restored:
                return
            restored_samples = restored[-1]["canary"]["verdict"]["samples"]
            final = snapshots or restored_samples[-1]["ranks"]
            if not full(final):
                return
            cycle = [
                [r["banks"], r["reserved"]]
                for r in sorted(final, key=lambda r: r["rank"])
            ]
            cycles = state["cycles"] + [cycle]
            lab.save(**dict(state, cycles=cycles))
            lab.emit("reserved")
            if len(cycles) == 3:
                lab.emit("three_cycles")
                if all(
                    x[0] <= 3 and x[1] <= y[1] and x[1] <= cycles[0][idx][1]
                    for idx, (x, y) in enumerate(zip(cycles[-1], cycles[-2]))
                ):
                    lab.emit("converged")


if __name__ == "__main__":
    if sys.argv[1:] == ["--check-host"]:
        from adapters.rsinner.adapter import submit

        reply = submit(os.environ["HSB_ENDPOINT"], dict(op="health", deadline_ms=5000))
        if (
            reply.get("ok") is not True
            or str(reply.get("pid", os.environ["HSB_ROOT_PID"]))
            != os.environ["HSB_ROOT_PID"]
        ):
            raise ValueError("host health or PID mismatch")
        if not Path(os.environ["HSB_RSINNER_DB"]).is_file():
            raise ValueError("missing RSInfer database")
        print("OBSERVER_READY")
    else:
        observe(Lab())
