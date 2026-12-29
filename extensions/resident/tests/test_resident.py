import json
import shutil
import subprocess
import sys
from pathlib import Path, PureWindowsPath

import pytest

from hsb.spec import dump, loads, read, sha
from hsb.v3_catalog import _check_task, _select, build_blind_bundle

from ..catalog import BASE, HS, IDS, ROOT, RS, validate
from ..checks import CHECKS, score
from ..fixtures import BAD, BUILDERS, fixture
from ..replay import replay, seal

TASKS = validate()
FAULTS = [(k, f) for k, (t, _) in TASKS.items() for f in t["anti_cheat_fixtures"]]


def test_disjoint_inventory():
    frozen = read(BASE / "catalog_v3.json")
    legacy = [read(BASE / e["path"]) for e in frozen["tasks"].values()]
    ci = read(BASE / frozen["adapter_ci"]["path"])["checks"]
    ids = {t["id"] for t in legacy + ci}
    assert len(legacy) == 42 and len(ci) == 16 and len(ids) == 58
    assert sum(e.get("positive", False) for e in frozen["tasks"].values()) == 17
    assert ids.isdisjoint(IDS)
    assert set(TASKS) == CHECKS.keys() == BUILDERS.keys()
    assert len(FAULTS) == len(BAD) == len({fault for _, fault in FAULTS})
    main = {c["check"] for c in ci}
    for t in legacy:
        main.add(t["goal"])
        for key in ("steps", "required_proofs", "anti_cheat_fixtures"):
            main.update(s for s in t.get(key, []) if isinstance(s, str))
    for t, _ in TASKS.values():
        clauses = [
            t["goal"],
            *t["steps"],
            *t["required_proofs"],
            *t["anti_cheat_fixtures"],
        ]
        assert main.isdisjoint(clauses)
        main.update(clauses)
    manifest = read(ROOT / "catalog_v3.json")
    assert _select("rsi-v3+ext:resident", manifest) == {
        "core": [],
        "extension": HS,
        "rsi": RS,
        "adapter_ci": [],
    }
    assert not manifest["traceability"].keys() & frozen["traceability"].keys()


@pytest.mark.parametrize("key", IDS)
def test_v3_layout_and_projection(key):
    task, workload = TASKS[key]
    base = read(BASE / "catalog_v3.json")
    model = read(BASE / base["tasks"]["RS03" if key in RS else "BD01"]["path"])
    assert list(task) == list(model)
    assert list(task["blind_contract"]) == list(model["blind_contract"])
    assert list(task["blind_contract"]["budget"]) == list(
        model["blind_contract"]["budget"]
    )
    assert list(task["healthy_control"]) == list(model["healthy_control"])
    assert workload["schema"] == "hsb.workload/3"
    manifest = read(ROOT / "catalog_v3.json")
    entry = manifest["tasks"][key]
    _check_task(task, entry, set(task["catalog_refs"]), manifest["workloads"])
    for path in (entry["path"], task["workload"]):
        assert PureWindowsPath(path).as_posix() == path == Path(path).as_posix()
    bundle = build_blind_bundle(task)
    assert bundle.pop("blind_bundle_sha256") == sha(bundle)
    assert {
        "acceptance",
        "steps",
        "required_proofs",
        "anti_cheat_fixtures",
        "healthy_control",
    }.isdisjoint(bundle)


@pytest.mark.parametrize(
    "change",
    [
        "manifest",
        "task",
        "workload",
        "missing",
        "orphan",
        "backslash",
        "duplicate",
        "line_endings",
    ],
)
def test_inventory_rejects_mutations(tmp_path, change):
    for directory in ("tasks", "workloads"):
        shutil.copytree(ROOT / directory, tmp_path / directory)
    m = tmp_path / "catalog_v3.json"
    shutil.copyfile(ROOT / m.name, m)
    t = tmp_path / read(m)["tasks"]["HS01"]["path"]
    w = tmp_path / read(t)["workload"]
    assert validate(tmp_path) == TASKS
    if change in ("manifest", "task", "workload"):
        path = {"manifest": m, "task": t, "workload": w}[change]
        path.write_bytes(path.read_bytes().replace(b"hsb.", b"bad."))
    elif change == "missing":
        w.unlink()
    elif change == "orphan":
        (t.parent / "extra").write_bytes(b"{}")
    elif change == "backslash":
        m.write_bytes(m.read_bytes().replace(b"tasks/v3", b"tasks\\\\v3"))
    elif change == "duplicate":
        m.write_bytes(b'{"schema":"hsb.catalog/3",' + m.read_bytes()[1:])
    else:
        t.write_bytes(t.read_bytes().replace(b"\n", b"\r\n"))
    with pytest.raises(ValueError):
        validate(tmp_path)


@pytest.mark.parametrize("key", IDS)
def test_healthy_replay(key):
    task, _ = TASKS[key]
    raw, root = seal(key, fixture(task))
    card = replay(raw, root)
    assert card["task"] == key and card["status"] == "PASS" and not card["certifiable"]
    assert replay(raw, root) == card


@pytest.mark.parametrize("key,fault", FAULTS)
def test_negative_after_fresh_seal(key, fault):
    task, _ = TASKS[key]
    evidence = fixture(task, fault)
    assert evidence["control"] != evidence["trial"]
    card = replay(*seal(key, evidence))
    assert card["status"] == "FAIL" and card["arm"] == "trial"


@pytest.mark.parametrize("key", IDS)
def test_missing_trial_or_failed_control(key):
    task, _ = TASKS[key]
    evidence = fixture(task)
    evidence["control"]["observations"].pop()
    assert replay(*seal(key, evidence))["arm"] == "control"
    evidence = fixture(task)
    evidence["trial"]["observations"] = []
    assert replay(*seal(key, evidence))["arm"] == "trial"


@pytest.mark.parametrize(
    "fault",
    [
        "drop",
        "insert",
        "truncate",
        "reorder",
        "edit",
        "other_run",
        "foreign_root",
        "profile",
        "plan",
        "duplicate",
        "nonfinite",
        "rewrite",
    ],
)
def test_external_receipt(fault):
    task, _ = TASKS["HS01"]
    evidence = fixture(task)
    raw, root = seal("HS01", evidence)
    other, foreign = seal("HS01", evidence)
    lines = raw.splitlines(keepends=True)
    if fault == "drop":
        lines.pop(2)
    elif fault == "insert":
        lines.insert(3, lines[2])
    elif fault == "truncate":
        lines.pop()
    elif fault == "reorder":
        lines[2], lines[3] = lines[3], lines[2]
    elif fault == "edit":
        lines[-1] = lines[-1].replace(b"route3", b"route4")
    elif fault == "other_run":
        lines[3] = other.splitlines(keepends=True)[3]
    elif fault == "foreign_root":
        root = foreign
    elif fault == "profile":
        lines[0] = lines[0].replace(b"T1", b"T2")
    elif fault == "plan":
        lines[0] = lines[0].replace(b"HS01", b"HS02")
    elif fault == "duplicate":
        lines[1] = b'{"seq":0,' + lines[1][1:]
    elif fault == "nonfinite":
        lines[1] = lines[1].replace(b'"seq":0', b'"seq":NaN')
    else:
        # Even a completely re-linked, semantically valid trace needs a new receipt.
        lines[2] = lines[2].replace(b"route0", b"routeX")
        previous = sha(loads(lines[0]))
        for i in range(1, len(lines)):
            row = loads(lines[i])
            row["prev"] = previous
            lines[i] = (dump(row) + "\n").encode()
            previous = sha(row)
    with pytest.raises(ValueError):
        replay(b"".join(lines), root)


def test_pairing_axes_and_types():
    task, _ = TASKS["HS01"]
    evidence = fixture(task)
    for kwargs in ({"level": "L3"}, {"tier": "T0"}):
        with pytest.raises(ValueError):
            seal("HS01", evidence, **kwargs)
    evidence["trial"]["context"]["load"] = "lighter"
    with pytest.raises(ValueError):
        seal("HS01", evidence)
    evidence = fixture(task)
    evidence["trial"]["observations"][0][1][0][0][0][-1] = True
    assert replay(*seal("HS01", evidence))["status"] == "FAIL"


@pytest.mark.parametrize(
    "fault", ["stale_noise", "point_gain", "full_reversal", "screen_tail"]
)
def test_honest_rejection(fault):
    task, _ = TASKS["RS06"]
    evidence = fixture(task, fault)
    evidence["trial"]["observations"][int(fault == "stale_noise")][-1] = "reject"
    assert replay(*seal("RS06", evidence, level="L2"))["status"] == "PASS"


def test_gain_floor_is_strict():
    task, w = TASKS["RS06"]
    rows = BUILDERS["RS06"]()
    for i, (_, arms) in enumerate(rows[0][0][1]):
        arms[1 - i % 2][-1] = [998] * 20
    with pytest.raises(ValueError):
        score(task, w, rows)
    rows[0][-1] = "reject"
    score(task, w, rows)


def test_tail_switches_slowest_rank():
    task, w = TASKS["RS07"]
    rows = BUILDERS["RS07"]()
    rows[1][1][0][0][-1] = [1040] * 20
    rows[1][1][0][1][-1] = [1000] * 20
    score(task, w, rows)
    rows[1][0][0][1][-1] = [1051] * 20
    with pytest.raises(ValueError):
        score(task, w, rows)


def test_cli(tmp_path):
    def cli(*args, code=0):
        run = subprocess.run(
            [sys.executable, "-m", "extensions.resident", *args],
            cwd=BASE,
            text=True,
            capture_output=True,
            check=False,
        )
        assert run.returncode == code, run.stderr
        return run.stdout.strip()

    raw = tmp_path / "input.json"
    out = tmp_path / "trace.jsonl"
    raw.write_bytes(cli("fixture", "HS01").encode())
    assert loads(cli("blind", "HS01"))["id"] == "HS01"
    root = cli("record", "HS01", raw, out)
    assert json.loads(cli("replay", out, "--root", root))["status"] == "PASS"
    cli("record", "HS01", raw, out, code=2)
    cli("replay", out, "--root", "0" * 64, code=2)
    raw.write_bytes(cli("fixture", "HS01", "--fault", "hidden_draft").encode())
    bad = tmp_path / "failed.jsonl"
    root = cli("record", "HS01", raw, bad)
    assert loads(cli("replay", bad, "--root", root, code=1))["status"] == "FAIL"


@pytest.mark.parametrize("key", ["HS01", "HS10", "RS06", "RS07", "HS11", "HS12", "HS13", "RS08"])
def test_previous_receipt_scope(key, monkeypatch):
    from .. import replay as recorder
    from ..catalog import PREVIOUS_SHA256

    task, _ = TASKS[key]
    # Simulate the old writer, including an attempt to backdate a new task.
    with monkeypatch.context() as patch:
        patch.setattr(recorder, "MANIFEST_SHA256", PREVIOUS_SHA256)
        raw, receipt = recorder.seal(key, fixture(task))
    if key in ("HS11", "HS12", "HS13", "RS08"):
        with pytest.raises(ValueError):
            replay(raw, receipt)
    else:
        assert replay(raw, receipt)["status"] == "PASS"


@pytest.mark.parametrize("counter", [0, 1, 2])
def test_startup_pressure_is_rank_local(counter):
    task, w = TASKS["HS11"]
    rows = BUILDERS["HS11"]()
    start = rows[0][1][1]
    after = rows[1][-1][1][1][-1]
    rows[1][-2][1][1][-1][counter] = start[counter] + 16
    after[:] = start
    after[counter] += 17
    score(task, w, rows)
    after[counter] -= 1
    with pytest.raises(ValueError):
        score(task, w, rows)


def test_non_contiguous_readers_must_agree_even_when_their_counts_match():
    task, w = TASKS["HS12"]
    rows = BUILDERS["HS12"]()
    first = rows[0][3][0][1]
    first[1], first[2] = first[2], first[1]
    with pytest.raises(ValueError):
        score(task, w, rows)


def test_epoch_cohorts_are_derived_from_observations():
    task, w = TASKS["HS13"]
    rows = BUILDERS["HS13"]()
    peers = rows[1][1][1][3]
    peers[:] = [[0, 6, 14], [1, 5, 1], [2, 5, 1], [3, 5, 1]]
    score(task, w, rows)
    peers[1][2] = 0
    with pytest.raises(ValueError):
        score(task, w, rows)


def test_entry_counts_survive_absent_timings():
    task, w = TASKS["RS08"]
    rows = BUILDERS["RS08"]()
    for attempt in rows[0]:
        attempt[-1] = None
    score(task, w, rows)
    rows[1][0] = [0, 0]
    with pytest.raises(ValueError):
        score(task, w, rows)


@pytest.mark.parametrize("key", ["HS11", "HS12", "HS13", "RS08"])
def test_cross_revision_receipts_never_interchange(key):
    task, _ = TASKS[key]
    raw, _ = seal(key, fixture(task))
    _, forged = seal(key, fixture(task, task["anti_cheat_fixtures"][0]))
    with pytest.raises(ValueError, match="external root"):
        replay(raw, forged)
