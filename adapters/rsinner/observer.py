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
        snapshots = json.loads(subprocess.check_output([cmd], timeout=10, pass_fds=fds))
        if not full(snapshots):
            raise ValueError("partial live snapshot")
    if lab.stage == "post_apply":
        lab.save(
            **dict(
                state,
                python_before={str(r["rank"]): r["python_calls"] for r in snapshots},
                post=snapshots,
            )
        )
        return
    if arm:
        lab.save(
            seq=seq,
            base=head,
            cycles=state.get("cycles", []),
            python_before={str(r["rank"]): r["python_calls"] for r in snapshots},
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
    if lab.task == "GB13":
        if tp < 2 or not failure or g["worker_failure"].get("operation") != "activate":
            return
        for r in failure:
            if r.get("error") and r["rank"] == 1:
                lab.emit("rank_failed", 1)
            elif not r.get("error") and r["version"] == target:
                lab.emit("rank_active", r["rank"])
        aborted = workers("abort")
        if "aborted" not in g or not aborted:
            return
        banks = [r["banks"] for r in rows + snapshots]
        if any(n > 1 for n in banks):
            lab.emit("bank_pollution")
        for _, retry in candidates[1:]:
            if retry["apply"]["target"] == target and any(
                r.get("strategy") == "reuse"
                for r in retry.get("prepare", {}).get("workers", [])
            ):
                lab.emit("reuse_pollution")
        if (
            head == base
            and not pending
            and banks
            and all(
                r["version"] == base and not r["pending"] for r in aborted + snapshots
            )
        ):
            lab.emit("converged")
        lab.save(**dict(state, banks=banks, transaction=tx))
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
            lab.emit("graph_replay")
        if (
            all(sum(r["hits"].values()) > 0 for r in samples.get(1, []))
            and 1 in samples
        ):
            post = {r["rank"]: r for r in state.get("post", [])}
            if full(snapshots) and set(post) == ranks:
                deltas = {}
                for r in snapshots:
                    a = post[r["rank"]]
                    hits = sum(v - a["marks"][k] for k, v in r["marks"].items())
                    if (
                        hits <= 0
                        or r["replays"] <= a["replays"]
                        or a["version"] != target
                    ):
                        return
                    deltas[r["rank"]] = hits
                for rank, hits in deltas.items():
                    lab.emit("marker", rank, infer_hits=hits)
        # Only a separate Python counter witness can exclude eager fallback.
        if full(snapshots) and all(
            r.get("python_calls") == state["python_before"].get(str(r["rank"]))
            and "python_calls" in r
            for r in snapshots
        ):
            lab.emit("python_control")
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
