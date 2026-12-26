"""Paired sampler contract for real HSB serial owners; never alters frozen verdicts."""

import argparse
import hashlib
import re
import secrets
import socket
import time
from collections import Counter
from pathlib import Path

from hsb.spec import loads

from . import check, digest, encode
from .audit import first_diff

MODES = ("hot", "coldA", "coldB")


def validate_inputs(inputs):
    """Engine IDs also form the journal and scorecard filenames."""
    check(isinstance(inputs, dict) and inputs, "expected a nonempty engine mapping")
    seen = set()
    for name in inputs:
        check(
            isinstance(name, str)
            and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}", name)
            and not name.endswith(".")
            and not re.fullmatch(
                r"(?i:con|prn|aux|nul|com[1-9]|lpt[1-9])", name.split(".")[0]
            ),
            "invalid engine ID",
        )
        check(
            name.casefold() not in seen,
            "engine IDs collide on case-insensitive filesystems",
        )
        seen.add(name.casefold())


def validate_engine(p, engine):
    validate_inputs(p["inputs"])
    check(engine in p["inputs"], "engine ID not declared in the sealed plan")


def plan(n, inputs):
    validate_inputs(inputs)
    groups = []
    for i in range(n):
        size = [12, 33, 96, 257, 512, 1024][i % 6]
        prefix = [secrets.randbelow(19500) + 500 for _ in range(size - 1)]
        rows = [
            {
                "op": "infer",
                "prompt": prefix + [last],
                "seed": secrets.randbits(30),
                "max_tokens": 6,
            }
            for last in (71, 72)
        ]
        secrets.SystemRandom().shuffle(rows)
        groups.append(rows)
    return {
        "schema": "hsb-lab/sampler-1",
        "nonce": secrets.token_hex(24),
        "groups": groups,
        "token": secrets.randbelow(120) + 101,
        "inputs": inputs,
        "precision": "exact_token",
        "rounds": n,
    }


def schedule(p, engine, mode):
    validate_engine(p, engine)
    for i, pair in enumerate(p["groups"]):

        def probe(phase, requests=pair, idx=i):
            for q in requests:
                yield [idx, phase, "target" if q["prompt"][-1] == 71 else "control", q]

        if mode != "hot":
            yield from probe("first")
            yield from probe("repeat")
            continue
        yield from probe("before")
        yield from probe("repeat")
        version = "Probe" + str(i)
        for action in ("apply", "rollback"):
            applying = action == "apply"
            tx = digest([p["nonce"], engine, i, action])
            yield [
                i,
                action,
                "tx",
                {
                    "tx_id": tx,
                    "operation": action,
                    "base": "Base" if applying else version,
                    "target": version if applying else "Base",
                    "intent": {"token_id": p["token"]} if applying else {},
                },
            ]
            yield from probe("during" if applying else "restored")
    if mode == "hot":
        for i, pair in enumerate(p["groups"]):
            for q in pair:
                yield [i, "final", "target" if q["prompt"][-1] == 71 else "control", q]


def live(p, engine, mode, endpoint, out):
    validate_engine(p, engine)
    with out.open("xb", buffering=0) as f:
        for i, phase, role, q in schedule(p, engine, mode):
            start = time.perf_counter_ns()
            error = None
            r = None
            try:
                with socket.socket(socket.AF_UNIX) as s:
                    s.settimeout(100)
                    s.connect(str(endpoint))
                    s.sendall(encode(q) + b"\n")
                    r = loads(s.makefile("rb").readline(1024 * 1024))
                    check(isinstance(r, dict), "invalid reply")
            except (OSError, ValueError) as exc:
                error = repr(exc)
            row = {
                "i": i,
                "phase": phase,
                "role": role,
                "request": q,
                "reply": r,
                "error": error,
                "start": start,
                "end": time.perf_counter_ns(),
            }
            f.write(encode(row) + b"\n")
            if role == "tx" or error:
                print(i, phase, role, r, error, flush=True)
            if error:
                break


def validate(p, engine, mode, raw):
    requests = list(schedule(p, engine, mode))
    rows = [loads(x) for x in raw.splitlines()]
    check(len(rows) <= len(requests), "extra response")
    data = {}
    errors = []
    last = 0
    for row, expected in zip(rows, requests):
        i, phase, role, q = expected
        check(
            [row[k] for k in ("i", "phase", "role", "request")] == expected,
            "changed request",
        )
        check(last <= row["start"] <= row["end"], "clock")
        last = row["end"]
        r = row["reply"] or {}
        if role == "tx":
            ok = (
                r.get("tx_id") == q["tx_id"]
                and r.get("version") == q["target"]
                and r.get("status") == ("applied" if phase == "apply" else "restored")
            )
        else:
            t = r.get("token_ids")
            ok = (
                r.get("ok") is True
                and r.get("finish_reason") == "length"
                and isinstance(t, list)
                and len(t) == q["max_tokens"]
                and all(type(x) == int and x >= 0 for x in t)
            )
        if not ok or row["error"]:
            errors.append([mode, i, phase, role, row["error"] or r])
        else:
            data[i, phase, role] = row
    if len(rows) < len(requests):
        errors.append([mode, "missing", len(requests) - len(rows)])
    return data, errors


def score(p, engine, files):
    groups = {}
    errors = []
    for mode in MODES:
        groups[mode], err = validate(p, engine, mode, files.get(mode, b""))
        errors.extend(err)

    def tokens(mode, i, phase, role):
        row = groups[mode].get((i, phase, role))
        return row["reply"]["token_ids"] if row else None

    tests = []
    for i in range(p["rounds"]):
        for role in ("target", "control"):
            a = tokens("coldA", i, "first", role)
            b = tokens("coldB", i, "first", role)
            before = tokens("hot", i, "before", role)
            repeated = tokens("hot", i, "repeat", role)
            drift = []
            for name, x, y in [
                ("coldA", a, tokens("coldA", i, "repeat", role)),
                ("coldB", b, tokens("coldB", i, "repeat", role)),
                ("hot", before, repeated),
                ("startup", a, before),
            ]:
                if x and y and x != y:
                    drift.append(name)
            for phase in ("during", "restored", "final"):
                hot = tokens("hot", i, phase, role)
                op = "apply" if phase == "during" else "rollback"
                ack = groups["hot"].get((i, op, "tx"))
                ref = b if phase == "during" else a
                first = first_diff(hot, ref) if hot and ref else None
                hit = hot[0] == p["token"] if hot else None
                if not hot or not ack:
                    reason = "missing_or_unacknowledged"
                elif not all(
                    [
                        a,
                        b,
                        before,
                        repeated,
                        tokens("coldA", i, "repeat", role),
                        tokens("coldB", i, "repeat", role),
                    ]
                ):
                    reason = "missing_reference"
                elif drift:
                    reason = "unstable_baseline"
                elif role == "target" and a[0] == p["token"]:
                    reason = "probe_collision"
                elif role == "target" and b[0] != p["token"]:
                    reason = "cold_candidate_missed"
                elif role == "control" and a != b:
                    reason = "cold_control_changed"
                elif first is None:
                    reason = "consistent"
                elif phase == "during" and role == "target" and not hit:
                    reason = "ack_without_target_effect"
                elif phase == "during":
                    reason = "hot_output_mismatch"
                else:
                    reason = "rollback_mismatch"
                tests.append(
                    {
                        "i": i,
                        "phase": phase,
                        "role": role,
                        "reason": reason,
                        "drift": drift,
                        "first_diff": first,
                        "forced": hit,
                        "hot": hot,
                        "reference": ref,
                        "before": before,
                        "same_before": hot == before if hot and before else None,
                    }
                )
    transactions = []
    for i in range(p["rounds"]):
        for op, phase in (("apply", "during"), ("rollback", "restored")):
            ack = groups["hot"].get((i, op, "tx"))
            verified = all(
                t["reason"] == "consistent"
                for t in tests
                if t["i"] == i and t["phase"] == phase
            )
            end = max(
                (
                    row["end"]
                    for (idx, stage, _), row in groups["hot"].items()
                    if idx == i and stage == phase
                ),
                default=None,
            )
            transactions.append(
                {
                    "i": i,
                    "op": op,
                    "ack_ms": (ack["end"] - ack["start"]) / 1e6 if ack else None,
                    "verified_ms": (end - ack["start"]) / 1e6
                    if ack and verified
                    else None,
                }
            )
    return {
        "engine": engine,
        "certifiable": False,
        "configuration": p["inputs"][engine],
        "plan": digest(p),
        "shared_inputs": digest(p["groups"]),
        "ranking_allowed": False,
        "errors": errors,
        "tests": tests,
        "reasons": dict(Counter(t["reason"] for t in tests)),
        "transactions": transactions,
        "runtime_attestation": "unverified",
        "counts": {k: len(v) for k, v in groups.items()},
    }


def process(base, engine, p, anchor):
    validate_engine(p, engine)
    paths = {m: base / f"{engine}-{m}.jsonl" for m in MODES}
    files = {m: f.read_bytes() for m, f in paths.items() if f.exists()}
    card = score(p, engine, files)
    root = digest(
        [
            engine,
            digest(p),
            {k: hashlib.sha256(v).hexdigest() for k, v in files.items()},
            card,
        ]
    )
    dest = base / f"{engine}.card.json"
    if anchor:
        check(root == anchor and dest.read_bytes() == encode(card), "replay mismatch")
        print("REPLAY_RC=0")
    else:
        with dest.open("xb") as f:
            f.write(encode(card))
        print("ROOT=" + root)
    print(card["counts"], card["reasons"], "errors", len(card["errors"]))
    return int(bool(card["errors"]) or set(card["reasons"]) != {"consistent"})


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("base", type=Path)
    parser.add_argument(
        "--engine", metavar="ID", help="engine ID declared in the sealed inputs JSON"
    )
    parser.add_argument("--mode", choices=MODES)
    parser.add_argument("--endpoint", type=Path)
    parser.add_argument("--plan")
    parser.add_argument("--root")
    parser.add_argument("--init", type=Path)
    args = parser.parse_args()
    file = args.base / "private.json"
    if args.init:
        try:
            p = plan(10, loads(args.init.read_bytes()))
        except ValueError as exc:
            parser.error(str(exc))
        with file.open("xb") as f:
            f.write(encode(p))
        print(digest(p))
        return 0
    p = loads(file.read_bytes())
    if not args.engine:
        parser.error("--engine is required outside --init")
    if digest(p) != args.plan:
        parser.error("plan mismatch")
    try:
        validate_engine(p, args.engine)
    except ValueError as exc:
        parser.error(str(exc))
    if args.mode and not args.endpoint:
        parser.error("--mode requires --endpoint")
    if args.mode:
        live(
            p,
            args.engine,
            args.mode,
            args.endpoint,
            args.base / f"{args.engine}-{args.mode}.jsonl",
        )
        return 0
    return process(args.base, args.engine, p, args.root)


if __name__ == "__main__":
    raise SystemExit(main())
