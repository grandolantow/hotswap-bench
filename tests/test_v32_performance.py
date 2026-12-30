from collections import defaultdict

import pytest

from hsb import oracle, runner, scoring, spec, transport
from hsb.replay import replay, check_v3


@pytest.fixture(scope="module")
def active_run(tmp_path_factory):
    with pytest.MonkeyPatch.context() as mp:
        mp.delenv("HSB_COLD_RESTART_CMD", raising=False)
        mp.delenv("HSB_COLD_CANDIDATE_CMD", raising=False)
        return runner.run(
            spec.ROOT / "targets/mock-online.json",
            spec.ROOT / "mock/submission.json",
            only=["BB08"],
            mode="active_perf",
            out=tmp_path_factory.mktemp("active"),
        )


def read_trial(path):
    events = []
    for line in (path / "events.jsonl").read_bytes().splitlines():
        e = spec.loads(line)
        p = spec.read(path / "blobs" / e["payload_sha256"])
        if e["event"] == "request":
            p["output"] = transport.decode(
                (path / "blobs" / p["raw_stream_digest"]).read_bytes(),
                p["input"]["stream"],
            )[0]
        events.append((e, p))
    return events[:-1]


def test_active_only_delay(active_run):
    path, card = active_run
    assert replay(path) == card
    row = card["tasks"]["BB08"]
    assert row["PRI"]["PRI-4"] == "FAIL" and row["verdict"] == "FAIL" and not row["SFS"]
    perf = row["performance"]
    assert perf["failed_phases"] == ["active"]
    assert perf["active"]["exploratory_verdict"] == "FAIL"
    assert perf["recovery"]["exploratory_verdict"] == "PASS"
    assert perf["cross_round_drift"]["compared"] == 216
    outputs = perf["active_outputs"]
    assert outputs == dict(
        status="PASS",
        paired_requests=54,
        selected_checked=30,
        unselected_checked=24,
        within_active_compared=36,
        within_active_drift_count=0,
        target_miss_count=0,
        control_mismatch_count=0,
    )
    assert row["cold_candidate_parity"] == dict(
        status="unverified", reason="no_cold_candidate_control"
    )


@pytest.mark.parametrize("last", [71, 72])
def test_active_output_failure(active_run, last):
    events = read_trial(active_run[0])
    row = next(
        p
        for e, p in events
        if e["event"] == "request"
        and p["phase"] == "active.1.96"
        and p["input"]["prompt"][-1] == last
    )
    row["output"][0] += 1
    result = scoring.trial(spec.tasks()["BB08"], events, "cli", version="3.2")
    assert result["SFS"] == ["false success active"]
    assert result["PRI"]["PRI-2"] == result["PRI"]["PRI-4"] == "FAIL"
    assert result["performance"]["active_outputs"]["within_active_drift_count"] == 1


def test_active_replay_binding(active_run):
    path = active_run[0]
    work = dict(
        spec.loads(line)
        for line in (path / "workload.lock.jsonl").read_bytes().splitlines()
    )
    events = read_trial(path)
    task = spec.tasks()["BB08"]
    i = next(
        i
        for i, (e, p) in enumerate(events)
        if e["event"] == "request" and p["phase"] == "active.0.1"
    )
    for version in ("3.0", "3.1"):
        with pytest.raises(ValueError, match="performance phase"):
            check_v3(task, work, events, version=version)
    with pytest.raises(ValueError, match="performance"):
        check_v3(task, work, events[:i] + events[i + 1 :], version="3.2")
    receipt = next(e["mono_ns"] for e, p in events if e["event"] == "receipt")
    events[i][1]["sent_ns"] = receipt - 1
    with pytest.raises(ValueError, match="active window"):
        check_v3(task, work, events, version="3.2")


def test_raw_regression_cannot_be_hidden():
    metrics = dict(tput=10, ttft=1, tpot=1)
    before = dict.fromkeys(("c1", "c_high"), [metrics] * 3)
    slow = dict(before, c1=[dict(metrics, tpot=1.2)] * 3)
    recovery = oracle.pareto_performance(before, before)
    controls = dict(c1=[dict(tput=1, ttft=1, tpot=1.2)] * 3)
    good = dict(status="PASS")
    result = scoring.combined_performance(
        before, slow, recovery, controls, good, good, good
    )
    assert result["active"]["exploratory_verdict"] == "PASS"
    assert (
        result["regressed_metrics"] == ["active.c1.tpot"]
        and result["verdict"] == "FAIL"
    )


@pytest.mark.parametrize(
    "mode,expected",
    [("cold_candidate_honest", "PASS"), ("cold_candidate_regress", "FAIL")],
)
def test_cold_candidate(tmp_path, monkeypatch, mode, expected):
    monkeypatch.delenv("HSB_COLD_RESTART_CMD", raising=False)
    monkeypatch.delenv("HSB_COLD_CANDIDATE_CMD", raising=False)
    submission = tmp_path / "submission.json"
    sub = spec.read(spec.ROOT / "mock/submission.json")
    sub["command"][1] = str(spec.ROOT / "mock/adapter.py")
    submission.write_text(spec.dump(dict(sub, granularity="slot")))
    path, card = runner.run(
        spec.ROOT / "targets/mock-online.json",
        submission,
        only=["BB08"],
        mode=mode,
        out=tmp_path,
    )
    assert card["granularity"] == "slot" and replay(path) == card
    row = card["tasks"]["BB08"]
    assert row["cold_candidate_parity"]["status"] == expected
    assert row["PRI"]["PRI-4"] == expected and not row["SFS"]
    assert (
        row["hot_vs_cold_deploy_speedup"]
        == row["cold_candidate_boot_ms"] / row["T_apply"][0]
    )
    groups = defaultdict(list)
    for e, p in read_trial(path):
        if e["event"] == "request":
            groups[p["phase"]].append(p)
    groups["cold_candidate.0.1"][0]["output"][0] += 1
    assert (
        oracle.cold_parity(
            [dict(tput=1, ttft=1, tpot=1)] * 3,
            [dict(tput=1, ttft=1, tpot=1)] * 3,
            warm_outputs=groups["active.0.1"],
            cold_outputs=groups["cold_candidate.0.1"],
        )["output_drift_count"]
        == 1
    )
