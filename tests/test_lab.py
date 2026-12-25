import copy
import json
import time

import pytest

from hsb_lab import digest
from hsb_lab.__main__ import DEFECTS, reference, replay, run
from hsb_lab.audit import audit, execution, first_diff
from hsb_lab.plan import jobs, make_plan
from hsb_lab.reference import Engine
from hsb_lab.telemetry import child_status, device_mib, interval, slope


def simulate(engines, contract="single"):
    plan = make_plan(engines, 1, 1, contract, 100)
    records = []
    for key, requests in jobs(plan):
        engine = Engine(key[1])
        rows = []
        for req in requests:
            start = time.perf_counter_ns()
            reply = getattr(engine, req["op"])(req)
            rows.append(
                {
                    "start": start,
                    "end": time.perf_counter_ns(),
                    "request": req,
                    "reply": dict(id=req["id"], **reply),
                }
            )
        records.append({"key": key, "rows": rows})
    return plan, records


@pytest.fixture(scope="module")
def cases():
    return simulate({k: reference(k) for k in DEFECTS})


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("clean", "consistent"),
        ("hot", "apply_output_error"),
        ("rollback", "restore_output_error"),
        ("drift", "unstable_baseline"),
        ("capture", "capture_only"),
        ("missing", "missing"),
        ("stale", "old_running"),
    ],
)
def test_attribution(cases, name, expected):
    card = audit(*cases)["cards"][name]
    assert expected in card["reasons"]
    assert card["coverage"] == 0.5
    if name in ("hot", "rollback"):
        assert card["veto"]
        assert any(
            f["within_tolerance"] and f["first_diff"] == 1
            for f in card["tests"][0]["findings"]
        )
    if name == "clean":
        assert not card["veto"]
        assert card["faults"] == [
            {
                "prepare": "recovered",
                "activate": "recovered",
                "timeout": "recovered",
                "restore": "isolated",
                "duplicate": "recovered",
            }
        ]
        assert all(
            t["verified_ms"] >= t["ack_ms"] for t in card["tests"][0]["transactions"]
        )


def test_traffic(cases):
    c = audit(*cases)["cards"]["mixed"]
    assert c["traffic"][0]["mixed_rate"] > 0 and c["veto"]


def test_drain():
    c = audit(*simulate({"mixed": reference("mixed")}, "drain"))["cards"]["mixed"]
    assert c["traffic"][0]["mixed_rate"] == 0


def test_corrupt(cases):
    plan, rows = copy.deepcopy(cases)
    with pytest.raises(ValueError):
        audit(plan, rows[:-1])
    rows[0]["rows"][1]["reply"]["id"] = rows[0]["rows"][0]["reply"]["id"]
    with pytest.raises(ValueError, match="receipt"):
        audit(plan, rows)


@pytest.mark.parametrize("field", ["seed", "weights", "sampling"])
def test_mismatch(cases, field):
    plan, rows = copy.deepcopy(cases)
    row = next(x for x in rows if x["key"][1:] == ["clean", "python", "coldB"])
    row["rows"][0]["reply"]["config"] = dict(
        row["rows"][0]["reply"]["config"], **{field: "different"}
    )
    card = audit(plan, rows)
    assert not card["same_config"] and not card["ranking_allowed"]
    assert "configuration_mismatch" in card["cards"]["clean"]["reasons"]


def test_fault_not_triggered(cases):
    plan, rows = copy.deepcopy(cases)
    row = next(x for x in rows if x["key"][1:] == ["clean", "python", "activate"])
    row["rows"][1]["reply"]["timeline"] = []
    assert audit(plan, rows)["cards"]["clean"]["faults"][0]["activate"] == "untriggered"


def test_device():
    ev = {
        "rank": 0,
        "request": "req",
        "tx": "tx",
        "start": 1,
        "end": 2,
        "kind": "device",
        "generation": 1,
        "impl": "b",
    }
    row = {"request": {"id": "req"}, "reply": {"events": [ev]}, "start": 0, "end": 3}

    def status():
        return execution(row, "tx", {"A": "a", "B": "b"}, 1, "B", 1, "graph")

    assert status() == "missing"
    ev["dispatch"] = "kernel"
    assert status() == "observed"
    ev["end"] = 4
    assert status() == "unbound"


def test_resources():
    assert device_mib(None, None) is None
    assert slope([1, None]) is None and slope([1, 1]) == 0 and slope([2, 4, 6]) == 2
    assert interval([True]) is None
    assert first_diff([1], [1, 2]) == 1
    child = {
        "executable_sha256": "hash",
        "namespace": [1],
        "role": "compiler",
        "has_device": False,
        "has_service_socket": False,
        "exited": True,
    }
    assert child_status(child, ["hash"]) == "compiler_exited"
    assert child_status(dict(child, has_device=True), ["hash"]) == "unverified"
    assert child_status({"role": "worker", "replaced": True}, []) == "worker_replaced"


def test_bundle(tmp_path, capsys):
    root = tmp_path / "trial"
    plan = make_plan({"clean": reference("clean")}, 1, 1, "single", 0)
    card = run(root, plan, 10)
    anchor = capsys.readouterr().out.split("ROOT=")[-1].strip()
    assert replay(root, anchor) == card
    assert digest(json.loads((root / "plan.json").read_bytes())) == digest(plan)
    for name in ("plan.json", "events.jsonl", "card.json", "host.log"):
        p = root / name
        raw = p.read_bytes()
        p.write_bytes(raw + b" ")
        with pytest.raises(ValueError, match="untrusted"):
            replay(root, anchor)
        p.write_bytes(raw)


def test_malformed_evidence(cases):
    plan, rows = copy.deepcopy(cases)
    row = next(x for x in rows if x["key"][1:] == ["clean", "python", "hot"])
    del row["rows"][1]["reply"]["tokens"]
    card = audit(plan, rows)
    assert card["errors"] and card["cards"]["clean"]["coverage"] == 0.25


def test_private_schedule():
    p = make_plan(
        {"clean": reference("clean"), "hot": reference("hot")}, 2, 1, "single", 0
    )
    assert p["groups"][0]["inputs"] != p["groups"][1]["inputs"]
    for key, requests in jobs(p):
        assert requests[0]["config"]["seed"] == p["groups"][key[0]]["seed"]
        assert all(
            "inputs" not in q and "order" not in q and "reference" not in q
            for q in requests
        )


def test_device_parsing(monkeypatch):
    import subprocess

    monkeypatch.setattr(
        subprocess, "check_output", lambda *a, **kw: "HBM Usage Rate(%) : 55"
    )
    assert device_mib("ascend", 0) is None
    monkeypatch.setattr(
        subprocess, "check_output", lambda *a, **kw: "HBM Used(MiB) : 114"
    )
    assert device_mib("ascend", 0) == 114
    monkeypatch.setattr(subprocess, "check_output", lambda *a, **kw: "345")
    assert device_mib("cuda", 0) == 345
