"""Run from the repository root with python -m extensions.resident."""

import argparse
from pathlib import Path

from hsb.spec import dump, read, require
from hsb.v3_catalog import build_blind_bundle

from .catalog import HS, IDS, MANIFEST_SHA256, RS, validate
from .fixtures import BAD, fixture, fixture_judge
from .replay import challenge, replay, seal


def selftest():
    results = {"healthy": 0, "negative": 0, "tampered": 0}
    tested = set()
    for key, (task, _) in validate().items():
        judge = fixture_judge(key)
        raw, root = seal(key, fixture(task), judge=judge)
        require(replay(raw, root)["status"] == "PASS", key)
        results["healthy"] += 1
        try:
            replay(raw[: raw.rfind(b"\n", 0, -1) + 1], root)
        except ValueError:
            results["tampered"] += 1
        else:
            raise ValueError(f"accepted truncation {key}")
        for name in task["anti_cheat_fixtures"]:
            require(name not in tested, name)
            tested.add(name)
            card = replay(*seal(key, fixture(task, name), judge=judge))
            require(card["status"] == "FAIL" and card["arm"] == "trial", name)
            results["negative"] += 1
    require(tested == BAD.keys(), "unindexed fault")
    return results


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    commands.add_parser("validate")
    commands.add_parser("selftest")
    blind = commands.add_parser("blind")
    blind.add_argument("task", choices=IDS)
    blind.add_argument("--private", type=Path)
    example = commands.add_parser("fixture")
    example.add_argument("task", choices=IDS)
    example.add_argument("--fault")
    example.add_argument("--judge", action="store_true")
    record = commands.add_parser("record")
    record.add_argument("task", choices=IDS)
    record.add_argument("input", type=Path)
    record.add_argument("output", type=Path)
    record.add_argument("--level")
    record.add_argument("--tier")
    record.add_argument("--judge", type=Path)
    check = commands.add_parser("replay")
    check.add_argument("input", type=Path)
    check.add_argument("--root", required=True)
    args = parser.parse_args()
    try:
        if args.action == "validate":
            print(
                dump(
                    {
                        "tasks": len(validate()),
                        "extension": len(HS),
                        "rsi": len(RS),
                        "sha256": MANIFEST_SHA256,
                    }
                )
            )
        elif args.action == "selftest":
            print(dump(selftest()))
        elif args.action == "record":
            raw, root = seal(
                args.task, read(args.input), level=args.level, tier=args.tier,
                judge=read(args.judge) if args.judge else None,
            )
            with args.output.open("xb") as out:
                out.write(raw)
            print(root)
        elif args.action == "replay":
            card = replay(args.input.read_bytes(), args.root)
            print(dump(card))
            return int(card["status"] != "PASS")
        else:
            task, _ = validate()[args.task]
            if args.action == "fixture":
                value = fixture_judge(args.task) if args.judge else fixture(task, args.fault)
            elif args.task == "RS08":
                require(args.private is not None, "RS08 requires --private FILE")
                value, private = challenge(task)
                with args.private.open("xb") as out:
                    out.write((dump(private) + "\n").encode())
            else:
                require(args.private is None, "only RS08 uses --private")
                value = build_blind_bundle(task)
            print(dump(value))
        return 0
    except (OSError, ValueError, KeyError, TypeError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    raise SystemExit(main())
