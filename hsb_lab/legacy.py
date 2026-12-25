"""Read-only, replay-first comparison of existing frozen HSB journals."""

import json
from collections import Counter

from hsb.replay import replay
from hsb.spec import loads, read

from . import check, digest, encode


def inspect(path):
    card = replay(path)
    check(
        encode(card) == encode(read(path / "scorecard.json")),
        "stored score differs from replay",
    )
    manifest = read(path / "manifest.lock.json")
    rows = [loads(line) for line in (path / "requests.jsonl").read_bytes().splitlines()]
    inputs = Counter(
        digest([r["phase"], r["expected_version"], r["input"]]) for r in rows
    )
    mismatches = [s for t in card["tasks"].values() for s in t.get("SFS", [])]
    return {
        "run_dir": str(path.resolve()),
        "REPLAY_RC": 0,
        "scorecard": card,
        "requests": len(rows),
        "sfs_entries": len(mismatches),
        "workload": manifest["workload_sha256"],
        "tasks": manifest["selected_tasks"],
        "input_sequence": digest([r["input"] for r in rows]),
    }, inputs


def compare_runs(paths):
    results = []
    inputs = []
    for path in paths:
        try:
            result, counter = inspect(path)
            inputs.append(counter)
        except (
            ValueError,
            TypeError,
            KeyError,
            OSError,
            IndexError,
            RuntimeError,
        ) as exc:
            result = {"run_dir": str(path), "REPLAY_RC": 1, "error": str(exc)}
        results.append(result)
    valid = len(results) == len(inputs)
    shared = None
    if valid:
        common = inputs[0].copy()
        for other in inputs[1:]:
            common &= other
        shared = common.total()
    paired = (
        valid
        and all(c == inputs[0] for c in inputs)
        and all(
            all(r[k] == results[0][k] for k in ("input_sequence", "workload", "tasks"))
            for r in results
        )
    )
    return {
        "runs": results,
        "shared_phase_inputs": shared,
        "same_input_schedule": paired,
        "attribution": "insufficient_cold_controls",
        "ranking_allowed": False,
    }


def main():
    import argparse
    from pathlib import Path

    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("paths", type=Path, nargs="+")
    p.add_argument("--out", type=Path, required=True)
    args = p.parse_args()
    check(len(args.paths) >= 2, "at least two run directories")
    report = compare_runs(args.paths)
    with args.out.open("x", encoding="utf-8") as f:
        json.dump(report, f, indent=2, ensure_ascii=False)
    for r in report["runs"]:
        print({k: v for k, v in r.items() if k != "scorecard"})
    print(
        "SHARED", report["shared_phase_inputs"], "PAIRED", report["same_input_schedule"]
    )
    return int(any(r["REPLAY_RC"] for r in report["runs"]))


if __name__ == "__main__":
    raise SystemExit(main())
