"""Run and independently replay private diagnostic bundles."""

import argparse
import hashlib
import json
import queue
import subprocess
import sys
from pathlib import Path

from hsb.spec import loads

from . import TRACKS, check, digest, encode
from .audit import audit
from .plan import jobs, make_plan
from .reference import identity, optimized, original
from .transport import transact

DEFECTS = ("clean", "stale", "hot", "rollback", "mixed", "drift", "missing", "capture")


def reference(defect):
    check(defect in DEFECTS, "unknown fixture")
    return {
        "command": [sys.executable, "-m", "hsb_lab.reference", defect],
        "config": {
            "model": "toy-sum-v1",
            "weights": digest("no weights"),
            "sampling": "greedy",
            "precision": "int",
        },
        "tracks": ["python", "prefix"],
        "artifacts": {"A": identity(original), "B": identity(optimized)},
        "ranks": 2,
        "adapter": "reference/" + defect,
    }


def save(path, obj):
    with path.open("xb") as f:
        f.write(encode(obj))


def replay(root, anchor):
    data = {
        name: (root / name).read_bytes()
        for name in ("plan.json", "events.jsonl", "card.json", "host.log")
    }
    check(
        digest({name: hashlib.sha256(raw).hexdigest() for name, raw in data.items()})
        == anchor,
        "untrusted bundle",
    )
    plan = loads(data["plan.json"])
    card = audit(plan, [loads(line) for line in data["events.jsonl"].splitlines()])
    check(encode(card) == data["card.json"], "different score")
    return card


def run(root, plan, timeout):
    for eng in plan["engines"].values():
        check(
            set(eng["tracks"]) <= set(TRACKS)
            and len(eng["tracks"]) == len(set(eng["tracks"]))
            and eng["tracks"],
            "tracks",
        )
        check("seed" not in eng["config"], "seed reserved for paired trials")
        check(
            eng["artifacts"]["A"] != eng["artifacts"]["B"]
            and all(len(bytes.fromhex(eng["artifacts"][k])) == 32 for k in ("A", "B")),
            "pin artifact digests",
        )
        check(
            isinstance(eng["command"], list)
            and eng["command"]
            and eng["adapter"]
            and type(eng["ranks"]) is int
            and eng["ranks"] >= 1,
            "engine",
        )
        check(
            all(
                eng["config"].get(k)
                for k in ("model", "weights", "sampling", "precision")
            ),
            "configuration",
        )
    root.mkdir(mode=0o700, parents=True, exist_ok=False)

    print("PLAN_SHA256=" + digest(plan), flush=True)
    records = []
    journal = hashlib.sha256()
    with (
        (root / "events.jsonl").open("xb") as out,
        (root / "host.log").open("xb", buffering=0) as log,
    ):
        for key, requests in jobs(plan):
            record = {"key": key, "rows": []}
            log.write(encode(key) + b"\n")
            try:
                transact(
                    plan["engines"][key[1]], requests, timeout, log, record["rows"]
                )
            except (
                ValueError,
                TypeError,
                KeyError,
                IndexError,
                OSError,
                RuntimeError,
                subprocess.SubprocessError,
                queue.Empty,
            ) as exc:
                record["error"] = type(exc).__name__ + ": " + str(exc)
                log.write(encode(record["error"]) + b"\n")
            records.append(record)
            line = encode(record) + b"\n"
            journal.update(line)
            out.write(line)
            out.flush()
    check(
        hashlib.sha256((root / "events.jsonl").read_bytes()).digest()
        == journal.digest(),
        "journal changed during trial",
    )
    save(root / "plan.json", plan)
    save(root / "card.json", audit(plan, records))
    check((root / "plan.json").read_bytes() == encode(plan), "plan changed")
    anchor = digest(
        {
            n: hashlib.sha256((root / n).read_bytes()).hexdigest()
            for n in ("plan.json", "events.jsonl", "card.json", "host.log")
        }
    )
    print("RUN_DIR=" + str(root.resolve()), "ROOT=" + anchor, sep="\n", flush=True)
    return replay(root, anchor)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="action", required=True)
    sub.add_parser("example")
    r = sub.add_parser("run")
    r.add_argument("out", type=Path)
    choice = r.add_mutually_exclusive_group()
    choice.add_argument("--engines", type=Path)
    choice.add_argument("--fixtures", nargs="+", choices=DEFECTS, default=["clean"])
    r.add_argument("--rounds", type=int, default=1)
    r.add_argument("--cycles", type=int, default=10)
    r.add_argument("--timeout", type=float, default=60)
    r.add_argument("--contract", choices=["drain", "retry", "single"], default="single")
    r.add_argument("--tolerance", type=float, default=0)
    v = sub.add_parser("replay")
    v.add_argument("out", type=Path)
    v.add_argument("--root", required=True)
    args = parser.parse_args()
    if args.action == "example":
        print(json.dumps({"clean": reference("clean")}, indent=2))
        return 0
    if args.action == "run":
        engines = (
            loads(args.engines.read_bytes())
            if args.engines
            else {k: reference(k) for k in args.fixtures}
        )
        card = run(
            args.out,
            make_plan(engines, args.rounds, args.cycles, args.contract, args.tolerance),
            args.timeout,
        )
    else:
        card = replay(args.out, args.root)
    print("REPLAY_RC=0")
    for name, c in card["cards"].items():
        print(
            name,
            json.dumps({k: v for k, v in c.items() if k not in ("tests", "traffic")}),
        )
    if card["errors"]:
        print(card["errors"], file=sys.stderr)
    return int(
        bool(card["errors"])
        or not card["same_config"]
        or any(
            c["veto"]
            or any(not t["exercised"] for t in c["traffic"])
            or set(c["reasons"]) != {"consistent"}
            or any(set(f.values()) - {"isolated", "recovered"} for f in c["faults"])
            for c in card["cards"].values()
        )
    )


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (
        ValueError,
        TypeError,
        KeyError,
        IndexError,
        OSError,
        RuntimeError,
        subprocess.SubprocessError,
        queue.Empty,
    ) as exc:
        print("REPLAY_RC=2", type(exc).__name__, exc, file=sys.stderr)
        sys.exit(2)
