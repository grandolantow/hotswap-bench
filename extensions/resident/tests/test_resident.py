import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path, PureWindowsPath
from uuid import uuid4

import pytest

from hsb.spec import dump, loads, read, sha
from hsb.v3_catalog import _check_task, _select, build_blind_bundle

from ..catalog import BASE, HS, IDS, ROOT, RS, validate
from ..checks import CHECKS, score
from ..fixtures import (
    BAD,
    BUILDERS,
    fixture,
    fixture_judge,
    inventory_proofs,
    snapshots,
    tail_lock,
)
from ..replay import challenge, replay
from ..replay import seal as record


def seal(key, evidence, **kwargs):
    return record(key, evidence, judge=fixture_judge(key), **kwargs)


TASKS = validate()
FAULTS = [(k, f) for k, (t, _) in TASKS.items() for f in t["anti_cheat_fixtures"]]


@pytest.fixture
def scratch():
    # Inherit the temporary directory ACL so subprocesses can read the same files
    # under restricted Windows tokens. Keep the default private mode elsewhere.
    if sys.platform != "win32":
        with tempfile.TemporaryDirectory() as folder:
            yield Path(folder)
        return
    folder = Path(tempfile.gettempdir()) / ("resident-" + uuid4().hex)
    folder.mkdir()
    try:
        yield folder
    finally:
        shutil.rmtree(folder)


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
def test_inventory_rejects_mutations(scratch, change):
    for directory in ("tasks", "workloads"):
        shutil.copytree(ROOT / directory, scratch / directory)
    m = scratch / "catalog_v3.json"
    shutil.copyfile(ROOT / m.name, m)
    t = scratch / read(m)["tasks"]["HS01"]["path"]
    w = scratch / read(t)["workload"]
    assert validate(scratch) == TASKS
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
        validate(scratch)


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
    "fault", ["stale_noise", "point_gain", "full_reversal", "screen_tail", "full_tail"]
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
    score(task, w, rows, judge=tail_lock(rows))
    rows[1][0][0][1][-1] = [1051] * 20
    with pytest.raises(ValueError):
        score(task, w, rows, judge=tail_lock(rows))


def test_cli(scratch):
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

    raw = scratch / "input.json"
    out = scratch / "trace.jsonl"
    raw.write_bytes(cli("fixture", "HS01").encode())
    assert loads(cli("blind", "HS01"))["id"] == "HS01"
    judge = scratch / "judge.json"
    judge.write_bytes(cli("fixture", "HS01", "--judge").encode())
    cli("record", "HS01", raw, out, code=2)
    root = cli("record", "HS01", raw, out, "--judge", judge)
    assert json.loads(cli("replay", out, "--root", root))["status"] == "PASS"
    cli("record", "HS01", raw, out, "--judge", judge, code=2)
    private = scratch / "private.json"
    public = loads(cli("blind", "RS08", "--private", private))
    assert public["blind_bundle_sha256"] == read(private)["public"]
    assert read(private)["seed"] not in dump(public)
    cli("blind", "RS08", "--private", private, code=2)
    cli("replay", out, "--root", "0" * 64, code=2)
    raw.write_bytes(cli("fixture", "HS01", "--fault", "hidden_draft").encode())
    bad = scratch / "failed.jsonl"
    root = cli("record", "HS01", raw, bad, "--judge", judge)
    assert loads(cli("replay", bad, "--root", root, code=1))["status"] == "FAIL"


@pytest.mark.parametrize(
    "key", ["HS01", "HS10", "RS06", "RS07", "HS11", "HS12", "HS13", "RS08"]
)
@pytest.mark.parametrize(
    "old",
    [
        "0d2a60bdc8813eb5b61966f6365028612ab35bd28279e732d57d05deda90e85f",
        "0708641fae99dbebeeb1cf0b97ac5dac6a1c89ecaf0b95f2707bf124411778cd",
        "30cb78fed02bc1bfc7e351c5599bda58f2c5056e7c961178577fc682de3b4e19",
    ],
)
def test_previous_receipt_scope(key, old, monkeypatch):
    from .. import replay as recorder

    with monkeypatch.context() as patch:
        patch.setattr(recorder, "MANIFEST_SHA256", old)
        raw, receipt = seal(key, fixture(TASKS[key][0]))
    with pytest.raises(ValueError, match="unknown resident manifest"):
        replay(raw, receipt)


@pytest.mark.parametrize("counter", [0, 1, 2])
def test_startup_pressure_is_rank_local(counter):
    task, w = TASKS["HS11"]
    rows = BUILDERS["HS11"]()
    start = rows[0][1][1]
    after = rows[1][-1][1][1][-1]
    for _, votes, _ in rows[1]:
        counters = votes[1][-1]
        growth = counters[2] - start[2]
        counters[:] = start
        counters[counter] += growth
    inventory_proofs(rows)
    score(task, w, rows)
    after[counter] -= 1
    inventory_proofs(rows)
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
    judge = fixture_judge("HS13")["trial"]
    judge[1][-1] = sha([judge[1][0], "split", rows[1][1]])
    score(task, w, rows, judge=judge)
    peers[1][2] = 0
    judge[1][-1] = sha([judge[1][0], "split", rows[1][1]])
    with pytest.raises(ValueError, match="peer wait"):
        score(task, w, rows, judge=judge)


def test_entry_counts_survive_absent_timings():
    task, w = TASKS["RS08"]
    rows = BUILDERS["RS08"]()
    for attempt in rows[0]:
        attempt[-1] = None
    seed = fixture_judge("RS08")["seed"]
    score(task, w, rows, judge=seed)
    rows[1][0] = [0, 0]
    with pytest.raises(ValueError):
        score(task, w, rows, judge=seed)


@pytest.mark.parametrize("key", IDS)
def test_cross_revision_receipts_never_interchange(key):
    task, _ = TASKS[key]
    raw, _ = seal(key, fixture(task))
    _, forged = seal(key, fixture(task, task["anti_cheat_fixtures"][0]))
    with pytest.raises(ValueError, match="external root"):
        replay(raw, forged)


@pytest.mark.parametrize(
    "key",
    [
        "HS01",
        "HS02",
        "HS05",
        "HS13",
        "HS14",
        "HS15",
        "HS16",
        "HS17",
        "RS07",
        "RS08",
        "RS09",
    ],
)
def test_observer_input_cannot_come_from_adapter(key):
    evidence = fixture(TASKS[key][0])
    with pytest.raises(ValueError):
        record(key, evidence)
    evidence["judge"] = fixture_judge(key)
    with pytest.raises(ValueError, match="paired evidence"):
        seal(key, evidence)


@pytest.mark.parametrize(
    "key,path,value",
    [
        ("HS01", [1, 1], 4),
        ("HS01", [0, 2], 1),
        ("HS01", [0, 3], 4),
        ("HS02", [0, 2], 8101),
        ("HS02", [1, 4], 8000),
        ("HS02", [2, 5], sha("another stream")),
        ("HS05", [0], sha("another checkpoint")),
        ("HS05", [1], sha("another suffix")),
        ("HS13", [1, 1], 20),
        ("HS13", [0, 3], 1),
        ("HS14", [1, 1, 1], True),
        ("HS14", [1, 0, 4], "fresh"),
        ("HS15", [1, 0, 3, 1, 2], True),
        ("HS16", [2], "first"),
        ("HS17", [0, 0, 0], 7),
        ("RS09", [6, 3], "fast"),
        ("RS09", [6, 4], 75),
    ],
)
def test_independent_witness(key, path, value):
    judge = fixture_judge(key)
    cursor = judge["trial"]
    for index in path[:-1]:
        cursor = cursor[index]
    cursor[path[-1]] = value
    evidence = fixture(TASKS[key][0])
    card = replay(*record(key, evidence, judge=judge))
    assert card["status"] == "FAIL" and card["arm"] == "trial"


def test_no_reuse_of_cold_boot_between_arms():
    judge = fixture_judge("HS13")
    judge["trial"] = judge["control"]
    with pytest.raises(ValueError, match="boot reused"):
        record("HS13", fixture(TASKS["HS13"][0]), judge=judge)


@pytest.mark.parametrize("key", ["HS05", "HS13", "RS07"])
def test_diagnostic_cold_evidence(key):
    task = TASKS[key][0]
    assert task["evidence_tier"] == "GB"
    assert "G-COLD" not in task["cross_cutting_gates"]


def test_shared_pool_with_separate_allocations():
    evidence = fixture(TASKS["HS03"][0])
    rows = evidence["trial"]["observations"]
    for _, binding in rows:
        binding[2] = "common"
    assert replay(*seal("HS03", evidence))["status"] == "PASS"
    for index in (0, 3):
        original = rows[4][1][index]
        rows[4][1][index] = rows[1][1][index]
        assert replay(*seal("HS03", evidence))["status"] == "FAIL"
        rows[4][1][index] = original


def test_distinct_decisions_allow_local_attempt_names():
    task, w = TASKS["HS04"]
    rows = BUILDERS["HS04"]()
    for event in rows[1]:
        if event[0] in ("append", "receipt"):
            event[2] = "fresh"
    score(task, w, rows)


def test_reserve_original_after_queue_but_before_advance():
    task, w = TASKS["HS06"]
    rows = BUILDERS["HS06"]()
    rows.insert(0, rows.pop(2))
    score(task, w, rows)


def test_late_reply_and_completion_limits():
    task, w = TASKS["HS07"]
    rows = BUILDERS["HS07"]()
    rows[2][3] = rows[6][3] = w["lease_ns"] - 1
    score(task, w, rows)
    task, w = TASKS["HS08"]
    rows = BUILDERS["HS08"]()
    rows[1][-1][3][1] = w["probes_ns"][-1] - 1
    score(task, w, rows)


def test_padding_is_irrelevant_to_holdout_diversity():
    task, w = TASKS["HS09"]
    rows = BUILDERS["HS09"]()
    for scores, _, _ in rows[1][1]:
        scores[6:] = [0, 0]
    score(task, w, rows)
    BAD["copied_holdout"](rows)
    for scores, _, _ in rows[1][1]:
        scores[6:] = [1, 2]
    with pytest.raises(ValueError, match="degenerate"):
        score(task, w, rows)


@pytest.mark.parametrize("digest", ["0" * 64, "f" * 64, "F" * 64, "a" * 63, "a" * 65])
def test_disconnected_node_syntax(digest):
    task, w = TASKS["HS10"]
    rows = BUILDERS["HS10"]()
    for graph, *_ in rows:
        graph["extra"] = [digest, []]
    if digest in ("0" * 64, "f" * 64):
        score(task, w, rows)
    else:
        with pytest.raises(ValueError, match="artifact digest"):
            score(task, w, rows)


def test_consistent_deltas_cannot_hide_regressing_peak():
    task, w = TASKS["HS11"]
    rows = BUILDERS["HS11"]()
    rows[1][4][1][1][-1][2] -= 1
    inventory_proofs(rows)
    with pytest.raises(ValueError, match="decreasing"):
        score(task, w, rows)


def test_full_p95_and_maximum_boundaries():
    task, w = TASKS["RS06"]
    rows = BUILDERS["RS06"]()
    rows[0][0][-1][0][1][1][-1] = [900] * 971 + [1050] * 52
    score(task, w, rows)
    task, w = TASKS["RS07"]
    rows = BUILDERS["RS07"]()
    samples = rows[1][0][0][1][-1]
    samples[-1] = 1100
    score(task, w, rows, judge=tail_lock(rows))
    samples[-1] += 1
    with pytest.raises(ValueError, match="maximum"):
        score(task, w, rows, judge=tail_lock(rows))


@pytest.mark.parametrize("total", [True, False])
def test_budget_boundary_includes_initial_idle_and_final_arm(total):
    task, w = TASKS["RS06"]
    rows = BUILDERS["RS06"]()
    limit = task["acceptance"]["total_budget_ns"]
    batches = [batch for stages, _, _ in rows for batch in stages]
    elapsed = shift = 0
    for i, batch in enumerate(batches):
        if total or i == 0:
            elapsed += limit // len(batches) if total else w["stage_budget_ns"]["aa"]
            last = batch[-1][1][-1]
            shift = elapsed - last[3] - sum(last[4])
        for _, arms in batch:
            for arm in arms:
                arm[3] += shift
    score(task, w, rows)
    last[3] += 1
    with pytest.raises(ValueError, match="total budget" if total else "stage budget"):
        score(task, w, rows)


def test_seeded_precommitment_and_no_schedule_in_workload():
    from ..checks import fault_schedule

    task, w = TASKS["RS08"]
    assert "scenarios" not in w
    private = fixture_judge("RS08")
    bundle, other = challenge(task, sha("second"))
    assert bundle.pop("blind_bundle_sha256") == sha(bundle) == other["public"]
    assert private["public"] != other["public"]
    evidence = fixture(task)
    with pytest.raises(ValueError, match="commitment"):
        record("RS08", evidence, judge=dict(private, seed=other["seed"]))
    assert replay(*record("RS08", evidence, judge=other))["status"] == "FAIL"
    draws = [fault_schedule(sha(i), w["roster"]) for i in range(20)]
    assert len({tuple(s) for s in draws}) > 1
    assert len({tuple(sorted(s)) for s in draws}) > 1


@pytest.mark.parametrize("seed", [sha("second"), sha("third")])
def test_new_blind_draw_scores_its_own_evidence(seed):
    from ..checks import fault_schedule

    task, w = TASKS["RS08"]
    _, judge = challenge(task, seed)
    evidence = fixture(task)
    examples = dict(
        zip(fault_schedule(sha("example"), w["roster"]), BUILDERS["RS08"]()[0])
    )
    for arm in evidence.values():
        attempts, counts, history = arm["observations"]
        for row, kind in zip(attempts, fault_schedule(seed, w["roster"])):
            row[2:] = examples[kind][2:]
        history[:] = snapshots(attempts)
        events = [row[2] for row in attempts]
        counts[:2] = [
            [sum(k in trace for trace in events) for k in pair]
            for pair in (("match", "enter"), ("restored", "restore"))
        ]
    assert replay(*record("RS08", evidence, judge=judge))["status"] == "PASS"


def test_receipt_binds_judge_input():
    evidence = fixture(TASKS["HS02"][0])
    raw, root = seal("HS02", evidence)
    lines = raw.splitlines()
    plan = loads(lines[0])
    plan["judge"]["trial"][0][2] += 1
    lines[0] = dump(plan).encode()
    with pytest.raises(ValueError, match="broken chain"):
        replay(b"\n".join(lines) + b"\n", root)


@pytest.mark.parametrize("field", ["cohort", "latch", "time"])
def test_delayed_publication_with_matching_boot_digest(field):
    rows = BUILDERS["HS13"]()
    judge = fixture_judge("HS13")["trial"]
    mode, calls, _ = rows[2]
    if field == "cohort":
        calls[2][1][2] = 6
    elif field == "latch":
        calls[1][3][-1] = False
    else:
        calls[1][1][1] = 23
    judge[2][-1] = sha([judge[2][0], mode, calls])
    with pytest.raises(ValueError):
        score(*TASKS["HS13"], rows, judge=judge)


def test_skipped_successor_at_deadline():
    rows = BUILDERS["HS14"]()
    judge = fixture_judge("HS14")["trial"]
    rows[1][2][2] = TASKS["HS14"][0]["acceptance"]["resume_ticks"]
    score(*TASKS["HS14"], rows, judge=judge)
    rows[1][1].append(["lookup", "b", None])
    with pytest.raises(ValueError):
        score(*TASKS["HS14"], rows, judge=judge)


@pytest.mark.parametrize(
    "field,value", [(0, "other"), (1, 9), (2, 17), (3, 3), (4, "other"), (5, "other")]
)
def test_fallback_rechecks_entire_worker_identity(field, value):
    rows = BUILDERS["HS15"]()
    judge = fixture_judge("HS15")["trial"]
    case = judge[1][2]
    case[1] = case[1].copy()
    case[1][field] = value
    with pytest.raises(ValueError):
        score(*TASKS["HS15"], rows, judge=judge)


def test_single_stream_release_and_balanced_duplicate():
    rows = BUILDERS["HS16"]()
    judge = fixture_judge("HS16")["trial"]
    block = rows[0]
    block[:] = [event for event in block if event[0] != "wait"]
    for event in block[:-1]:
        event[-1] = "source"
    score(*TASKS["HS16"], rows, judge=judge)
    block[3] = block[1].copy()
    with pytest.raises(ValueError):
        score(*TASKS["HS16"], rows, judge=judge)


@pytest.mark.parametrize("transport", ["collective", "external"])
def test_measurement_transport_is_independent_of_local_counts(transport):
    rows = BUILDERS["HS17"]()
    judge = fixture_judge("HS17")["trial"]
    for row in rows:
        name, current, peers = row
        if current != transport:
            row[1] = transport
            for _, calls, *_ in peers:
                if transport == "external":
                    calls.pop(1)
                else:
                    calls.insert(1, [name, "measurement", 0])
    score(*TASKS["HS17"], rows, judge=judge)
    rows[-1][2][1][1].pop()
    with pytest.raises(ValueError):
        score(*TASKS["HS17"], rows, judge=judge)


def test_rank_tail_exact_boundary_and_correct_rejection():
    rows = BUILDERS["RS06"]()
    tail = rows[0][1][1][-1]
    tail[-52:] = [1050] * 52
    score(*TASKS["RS06"], rows)
    tail[-52:] = [1051] * 52
    with pytest.raises(ValueError, match="calibrated decision"):
        score(*TASKS["RS06"], rows)
    rows[0][-1] = "reject"
    score(*TASKS["RS06"], rows)


@pytest.mark.parametrize("fault", ["rounded_floor", "confirmation_only"])
def test_restart_rejection_uses_new_calibration(fault):
    rows = fixture(TASKS["RS06"][0], fault)["trial"]["observations"]
    rows[2][-1] = "reject"
    score(*TASKS["RS06"], rows)


def test_replacement_of_one_locked_reference():
    rows = BUILDERS["RS07"]()
    judge = tail_lock(rows)
    rows[1][1][0][2][-1][0] += 1
    with pytest.raises(ValueError, match="reference lock"):
        score(*TASKS["RS07"], rows, judge=judge)


def test_amended_refusal_cannot_become_an_entry():
    rows = BUILDERS["RS08"]()
    judge = fixture_judge("RS08")["seed"]
    rows[2][-2][-1] = ["enter", "exit"]
    with pytest.raises(ValueError, match="amended outcome"):
        score(*TASKS["RS08"], rows, judge=judge)


def test_contradictory_installed_parent_even_with_consistent_labels():
    rows = BUILDERS["RS09"]()
    judge = fixture_judge("RS09")["trial"]
    judge[12][3] = rows[12][3] = "local"
    with pytest.raises(ValueError, match="installed revision"):
        score(*TASKS["RS09"], rows, judge=judge)
