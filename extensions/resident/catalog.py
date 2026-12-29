"""Validate the separate resident index without changing frozen pack resolution."""

import json
from pathlib import Path

from hsb.spec import loads, read, require, sha
from hsb.v3_catalog import MANIFEST_SHA256 as BASE_SHA256
from hsb.v3_catalog import (
    _check_task,
    _neutral,
    _select,
    build_blind_bundle,
)

ROOT = Path(__file__).resolve().parent
BASE = ROOT.parents[1]
PREVIOUS_SHA256 = "0708641fae99dbebeeb1cf0b97ac5dac6a1c89ecaf0b95f2707bf124411778cd"
MANIFEST_SHA256 = "30cb78fed02bc1bfc7e351c5599bda58f2c5056e7c961178577fc682de3b4e19"
HS = [f"HS{i:02}" for i in range(1, 14)]
RS = ["RS06", "RS07", "RS08"]
IDS = HS + RS


def _document(path, digest=None):
    require(path.is_file() and not path.is_symlink(), f"missing or linked {path.name}")
    raw = path.read_bytes()
    if digest is not None:
        require(sha(raw) == digest, f"SHA-256 mismatch for {path.name}")
    obj = loads(raw)
    pretty = json.dumps(obj, ensure_ascii=False, indent=2) + "\n"
    require(raw == pretty.encode(), f"noncanonical formatting in {path.name}")
    _neutral(raw, obj, path)
    return obj


def _previous_index(m):
    """Reconstruct the first release from the unchanged rows, never from the journal."""
    packs = dict(m["packs"])
    packs["ext:resident"] = HS[:10]
    packs["rsi-v3"] = RS[:2]
    keys = packs["ext:resident"] + packs["rsi-v3"]
    paths = {f"workloads/v3/{key.lower()}_v3.json" for key in keys}
    previous = {
        **m,
        "tasks": {k: m["tasks"][k] for k in keys},
        "workloads": {p: m["workloads"][p] for p in paths},
        "packs": packs,
        "traceability": {
            ref: row for ref, row in m["traceability"].items()
            if set(row["targets"]) <= set(keys)
        },
    }
    require(sha(previous) == PREVIOUS_SHA256, "previous index changed")
    return keys


def validate(root=ROOT, *, manifest_digest=MANIFEST_SHA256):
    root = Path(root)
    m = _document(root / "catalog_v3.json")
    require(sha(m) == MANIFEST_SHA256, "resident manifest SHA-256")
    base = read(BASE / "catalog_v3.json")
    require(sha(base) == BASE_SHA256, "base catalog changed")
    require(
        m["source_sha256"]
        == sha((BASE / "catalog_v3.json").read_bytes().replace(b"\r\n", b"\n")),
        "source",
    )
    require(
        list(m) == list(base)
        and m["schema"] == "hsb.catalog/3"
        and m["version"] == "3.0"
    )
    ci = base["adapter_ci"]
    require(m["adapter_ci"] == dict(ci, path="../../" + ci["path"]))
    require(
        sha((BASE / ci["path"]).read_bytes().replace(b"\r\n", b"\n")) == ci["sha256"]
        and not ci["scored"]
    )
    require(m["cold_protocol"] == base["cold_protocol"])
    tasks = m["tasks"]
    require(list(tasks) == IDS and not tasks.keys() & base["tasks"].keys())
    require(
        _select("all-v3", m)
        == {"core": [], "extension": HS, "rsi": RS, "adapter_ci": []}
    )
    expected = {e["path"] for e in tasks.values()} | set(m["workloads"])
    for folder in ("tasks", "workloads"):
        directory = root / folder
        items = list(directory.rglob("*"))
        require(
            not directory.is_symlink() and not any(p.is_symlink() for p in items),
            "linked tree",
        )
        actual = {p.relative_to(root).as_posix() for p in items if p.is_file()}
        require(
            actual == {p for p in expected if p.startswith(folder + "/")},
            f"inventory {folder}",
        )
    records = {}
    for key, e in tasks.items():
        t = _document(root / e["path"], e["sha256"])
        ref = next(ref for ref, row in m["traceability"].items() if key in row["targets"])
        require(m["traceability"][ref] == {"category": "B", "targets": [key]})
        require(t["id"] == key == Path(e["path"]).stem)
        _check_task(t, e, {ref}, m["workloads"])
        build_blind_bundle(t)
        require(
            t["healthy_control"]["required"] is True
            and t["healthy_control"]["expected"] == "PASS"
        )
        path = t["workload"]
        w = _document(root / path, m["workloads"][path])
        require(w["schema"] == "hsb.workload/3")
        records[key] = (t, w)
    if manifest_digest == PREVIOUS_SHA256:
        return {k: records[k] for k in _previous_index(m)}
    require(manifest_digest == MANIFEST_SHA256, "unknown resident manifest")
    return records
