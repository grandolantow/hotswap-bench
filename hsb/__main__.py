"""Command line for locked catalogs, standalone metrics and journaled runs."""

import argparse
import json
import os
from pathlib import Path
import sys
import subprocess

from . import metrics8, quickstart, spec, v3_catalog
from .replay import exit_code, replay
from .runner import MissingObserver, run
from .selftest import selftest

PACKS = {
    "smoke": "Basic behavior and rollback",
    "core-v2": "Frozen live mutation and recovery suite",
    "ext:delivery": "Delivery, transaction and cold parity",
    "ext:deepwater": "Deep execution and state checks",
    "ext:abi": "Interface and binary compatibility",
    "ext:soak_quant": "Soak and quantization",
    "ext:distributed": "Distributed execution",
    "ext:boundary": "Honest boundary controls",
    "rsi-v3": "Blind autonomous challenges",
    "ext-v3": "All extension suites",
    "all-v3": "All scored tasks",
    "adapter-ci": "Unscored adapter checks",
}


def catalog():
    result = v3_catalog.validate_v3_catalog(spec.ROOT)
    spec.require(result["ok"], result.get("error", "invalid v3 catalog"))
    return spec.read(spec.ROOT / "catalog_v3.json")


def list_packs():
    print("PACK                 COUNT  TRACKS     DESCRIPTION")
    for name in catalog()["packs"]:
        groups = v3_catalog.resolve_pack(name, spec.ROOT)
        tracks = ",".join(f"T{i}" for i, ids in enumerate(groups.values(), 1) if ids)
        print(
            f"{name:<20} {sum(map(len, groups.values())):>5}  {tracks:<10} {PACKS[name]}"
        )


def task_command(args):
    index = catalog()["tasks"]
    spec.require(
        args.task in index, "unknown scored task. Run python3 -m hsb list-packs"
    )
    task = spec.read(spec.ROOT / index[args.task]["path"])
    if args.action == "render-md":
        if index[args.task]["track"] == 1:
            print(spec.render_task_md(task), end="")
        else:
            print(
                f"# {task['id']} · {task['goal']}\n\nTrack {task['track']} · {task['pack']}\n"
            )
            print("\n".join(f"{i}. {step}" for i, step in enumerate(task["steps"], 1)))
            print(
                "\n```json\n" + json.dumps(task, indent=2, ensure_ascii=False) + "\n```"
            )
        return
    spec.require(task.get("track") == 3, "export-blind requires RS01..RS05")
    bundle = v3_catalog.build_blind_bundle(task)
    out = Path(args.out)
    out.mkdir(mode=0o700, parents=True, exist_ok=True)
    path = out / (args.task + ".json")
    with path.open("x") as f:
        f.write(spec.dump(bundle) + "\n")
    print(f"{path} blind_bundle_sha256={bundle['blind_bundle_sha256']}")


def score_metrics(path):
    raw = spec.read(Path(path))
    spec.require(isinstance(raw, dict), "expected a metrics object")
    doc = raw.get("metrics", raw)
    rates = metrics8.validate_metrics_8(doc)
    if "metrics" in raw:
        spec.require(
            set(raw) == {"metrics", "context"} and isinstance(raw["context"], dict),
            "expected metrics and context",
        )
        try:
            cards = metrics8.render_four_card_summary(doc, **raw["context"])
        except TypeError as exc:
            raise ValueError(f"invalid summary context: {exc}") from exc
    else:
        # The eight sections contain no judge verdicts or core coverage counts.
        cards = metrics8.render_four_card_summary(
            doc,
            rows=[{"verdict": "UNVERIFIED"}],
            positive_passed=0,
            positive_claimed=0,
            recovery_rates=dict.fromkeys(metrics8.RECOVERY),
            resource_violations=0,
            traffic_violations=0,
        )
        cards["live_mutation"] = dict.fromkeys(cards["live_mutation"])
        cards["safety"].update(
            zero_sfs=None, resource_violations=None, traffic_violations=None
        )
    cards["autonomous_efficiency"].update({k: v for k, v in rates.items() if k != "ok"})
    print(spec.dump(cards))


def main():
    p = argparse.ArgumentParser(prog="hsb")
    s = p.add_subparsers(dest="action", required=True)
    s.add_parser("validate").add_argument("--v2-only", action="store_true")
    s.add_parser("list-packs")
    for name in ("render-md", "export-blind"):
        a = s.add_parser(name)
        a.add_argument("--task", required=True)
        if name == "export-blind":
            a.add_argument("--out", required=True)
    s.add_parser("score-metrics8").add_argument("path")
    for name in ("doctor", "quickstart"):
        a = s.add_parser(name)
        a.add_argument(
            "--engine",
            default="mock",
            choices=["mock", "rsinner", "redrsi" if name == "doctor" else "agent"],
        )
        a.add_argument("--model")
        a.add_argument("--rsinner-dir")
        a.add_argument("--mode", choices=["auto", "serial", "graph"], default="auto")
        if name == "quickstart":
            a.add_argument("--pack", choices=["smoke", "core", "compatible"])
            a.add_argument("--only", type=lambda v: [k.strip() for k in v.split(",")])
            a.add_argument("--out", default="runs")
            a.add_argument("--dry-run", action="store_true")
            a.add_argument("--skip-selftest", action="store_true")
            a.add_argument("--task", default="BB01")
            a.add_argument("--signals-dir")
            a.add_argument(
                "--launch",
                action="store_true",
                help="start the signals judge against an existing HTTP target",
            )
    s.add_parser("selftest").add_argument(
        "--all-cheats", action="store_true", required=True
    )
    a = s.add_parser("run")
    for k in ("target", "submission"):
        a.add_argument("--" + k, required=True)
    a.add_argument(
        "--pack", choices=["smoke", "core", "compatible", "all"], default="smoke"
    )
    a.add_argument("--only", type=lambda v: [k.strip() for k in v.split(",")])
    a.add_argument("--allow-destructive", action="store_true")
    a.add_argument("--out", default="runs")
    a = s.add_parser("replay")
    a.add_argument("run_dir")
    a.add_argument("--root-digest")
    a.add_argument("--require-pass", action="store_true")
    args = p.parse_args()
    if args.action == "validate":
        quickstart.validate(args.v2_only)
    elif args.action == "list-packs":
        list_packs()
    elif args.action in ("render-md", "export-blind"):
        task_command(args)
    elif args.action == "score-metrics8":
        score_metrics(args.path)
    elif args.action == "doctor":
        quickstart.doctor(args)
    elif args.action == "quickstart":
        quickstart.start(args)
    elif args.action == "selftest":
        res = selftest()
        print(spec.dump(res), f"{len(res)}/{len(res)} PASS")
    elif args.action == "run":
        if args.allow_destructive:
            os.environ["HSB_ALLOW_DESTRUCTIVE"] = "1"
        path, card = run(
            args.target, args.submission, args.pack, args.out, only=args.only
        )
        print(path)
        print(spec.dump(card))
        return exit_code(card)
    else:
        card = replay(args.run_dir, args.root_digest)
        print(spec.dump(card))
        return exit_code(card, require_pass=args.require_pass)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except MissingObserver as exc:
        print(
            spec.dump(
                dict(
                    status="MISSING_OBSERVER_CAPABILITY",
                    reason=str(exc),
                    integrity_verified=False,
                    execution_complete=False,
                    pack_passed=False,
                    Zero_SFS_veto=False,
                    certifiable=False,
                )
            ),
            file=sys.stderr,
        )
        sys.exit(3)
    except (
        ValueError,
        TypeError,
        IndexError,
        AttributeError,
        OverflowError,
        OSError,
        KeyError,
        RuntimeError,
        subprocess.SubprocessError,
    ) as exc:
        print(f"FAIL: {exc}", file=sys.stderr)
        sys.exit(2)
