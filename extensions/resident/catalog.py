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
MANIFEST_SHA256 = "dec050c529d23fb44909035308990a0e37a9b5d6806755993c8a42fa08f4f17e"
HS = [f"HS{i:02}" for i in range(1, 18)]
RS = ["RS06", "RS07", "RS08", "RS09"]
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
        ref = next(
            ref for ref, row in m["traceability"].items() if key in row["targets"]
        )
        require(m["traceability"][ref] == {"category": "B", "targets": [key]})
        require(t["id"] == key == Path(e["path"]).stem)
        _check_task(t, e, {ref}, m["workloads"])
        build_blind_bundle(t)
        require(
            ("G-COLD" in t["cross_cutting_gates"]) == (t["evidence_tier"] == "formal"),
            "cold gate requires formal evidence",
        )
        if key == "RS06":
            minutes = t["blind_contract"]["budget"]["wall_min"]
            require(t["acceptance"]["total_budget_ns"] == minutes * 60_000_000_000)

        require(
            t["healthy_control"]["required"] is True
            and t["healthy_control"]["expected"] == "PASS"
        )
        path = t["workload"]
        w = _document(root / path, m["workloads"][path])
        require(w["schema"] == "hsb.workload/3")
        records[key] = (t, w)
    require(manifest_digest == MANIFEST_SHA256, "unknown resident manifest")
    return records
