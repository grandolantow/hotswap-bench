"""v3 evidence contracts. No device, framework or network access needed."""

from copy import deepcopy

import pytest

from adapters.lhs_route_a import adapter as lhs
from hsb import gates, observer, oracle, spec
from hsb.replay import check_v3, replay
from hsb.runner import run
from mock.execution import unit


@pytest.mark.parametrize(
    "case",
    ["nested", "disabled", "duplicate", "failed", "wrong_dp", "missing", "conflict"],
)
def test_route_ready(monkeypatch, case):
    ping = {"tp_size": 1, "dp_size": 2 if case == "wrong_dp" else 1}
    if case == "conflict":
        ping["tp"] = 2
    routes = {
        "qwen_attn_gate": {"active": True},
        "swiglu": {"active": case != "disabled"},
    }
    if case == "missing":
        del routes["swiglu"]
    reply = {
        "ping": {"ok": True, "result": {"parallel_config": ping}},
        "p0_manifest": {
            "ok": True,
            "data": {"ok": case != "failed", "manifest": {"routes": routes}},
        },
    }
    if case == "duplicate":
        reply["ping"]["result"] = [ping, ping]
    monkeypatch.setattr(lhs, "call", lambda action: reply[action])
    assert lhs.ready() is (case == "nested")


@pytest.mark.parametrize("metric", ["ttft_p95", "tpot_p95", "e2e_p95"])
@pytest.mark.parametrize("tier", ["c1", "c_high"])
def test_p95(metric, tier):
    r = dict(tput=1, ttft=1, tpot=1, ttft_p95=1, tpot_p95=1, e2e_p95=1)
    before = dict(c1=[r] * 3, c_high=[r] * 3)
    for value, fail in [(1.10, False), (1.11, True)]:
        after = dict(before, **{tier: [dict(r, **{metric: value})] * 3})
        report = oracle.pareto_performance(before, after)
        assert (tier + "." + metric in report["regressed_metrics"]) is fail


def test_adjusted_estimate():
    a = dict(tput=1, ttft=1, tpot=1)
    b = dict(tput=0.85, ttft=1.2, tpot=1.2)
    report = oracle.performance([a] * 14, [b] * 14, sham=[b] * 14, independent=True)
    assert report["verdict"] == "PASS"
    assert all(
        v["ratio"] == 1 and v["ci"] == [1, 1] for v in report["metrics"].values()
    )


def test_fisher():
    assert oracle.fisher_greater(1, 56, 2, 16) == pytest.approx(0.12206573)
    g = {
        f"{label}.{i}.96": [dict(input=j, output=[1]) for j in range(8)]
        for label in ("before", "after", "sham_before", "sham_after")
        for i in range(3)
    }
    for j in range(4):
        g["sham_after.1.96"][j]["output"] = [2]
        for i in (1, 2):
            g[f"after.{i}.96"][j]["output"] = [2]
    r = oracle.cross_round_drift(g)
    assert r["fisher_p"] < 0.05 and r["excess"] >= 3 and r["status"] == "FAIL"


@pytest.mark.parametrize(
    "change", [{"ttft": 12}, {"tpot": 8}, {"tput": 80}, {"tput": 120}, {"tpot": 0}]
)
def test_two_sided(change):
    a = dict(tput=100, ttft=10, tpot=10)
    assert (
        oracle.cold_parity([a], [dict(a, **change)])["verdict"] == "FAIL_COLD_MISMATCH"
    )


def test_pair_multiset():
    r = dict(tput=1, ttft=1, tpot=1)
    x, y = [dict(input=i, output=[1]) for i in (1, 2)]
    for cold in ([y, y], [x], [x, y], []):
        result = oracle.cold_parity([r], [r], warm_outputs=[x, x], cold_outputs=cold)
        assert not result["pairing_valid"] and result["status"] == "FAIL"


@pytest.mark.parametrize(
    "field,value",
    [
        ("candidate_hits", 1),
        ("infer_hits", 0),
        ("infer_hits", True),
        ("graph_replays", 0),
        ("decode_python_calls_delta", 1),
        ("bucket", "other"),
        ("request_id", "a"),
    ],
)
def test_restored_unit(field, value):
    op = dict(
        task_id="GB07",
        tx_id="t",
        intent={"challenge": "x"},
        candidate_digest=spec.sha("i"),
    )
    ids = {"A": ["a"], "restoreA": ["r"]}
    rows = [(s, unit(op, s, 0, ids)) for s in ("arm", "active", "restored")]

    def check():
        return gates.execution(op, rows, {0: {"marker"}}, ["marker"], ids, 1)

    assert check() is None
    rows[-1][1][field] = value
    assert check()


def test_execution_roundtrip(tmp_path, monkeypatch):
    monkeypatch.setenv("HSB_OBSERVER", str(spec.ROOT / "mock/observer.py"))
    monkeypatch.setenv("HSB_MOCK_OBSERVER_MODE", "verified")
    p, c = run(
        spec.ROOT / "targets/mock-online.json",
        spec.ROOT / "mock/submission.json",
        out=tmp_path,
        only=["GB04", "GB07"],
    )
    assert replay(p) == c and c["pack_passed"]
    assert all(t["execution"]["status"] == "PASS" for t in c["tasks"].values())


def test_time_conservation():
    def verify(parts):
        events = [
            (dict(event=k, tx="t", mono_ns=t, source="independent_device_observer"), p)
            for k, t, p in [
                ("submit", 0, {}),
                ("receipt", 100_000_000, {}),
                ("phase_times", 101_000_000, parts),
            ]
        ]
        check_v3({"workload": "w"}, {"w": []}, events)

    verify(dict(cold_boot_ms=100, aot_compile_ms=90))
    verify(dict(compile_ms=100, capture_ms=1))
    for p in [
        dict(cold_boot_ms=100, aot_compile_ms=110),
        dict(compile_ms=100, capture_ms=2),
        dict(compile_ms=90, cold_boot_ms=100, aot_compile_ms=90),
        dict(compile_ms=-1),
    ]:
        with pytest.raises(ValueError, match="conservation"):
            verify(p)


def test_hbm_per_device():
    row = dict(fd=1, rss=1, device_mb={"0": 10000, "1": 10000})
    samples = [dict(members=[deepcopy(row)]) for _ in range(4)]
    limits = spec.tasks()["GB11"]["oracle"]
    assert observer.converged(samples, limits)
    samples[-1]["members"][0]["device_mb"] = {"0": 8500, "1": 10626}
    assert observer.converged(samples, limits) is False
    del samples[1]["members"][0]["device_mb"]["0"]
    assert observer.converged(samples, limits) is False  # device 1 still leaks
    samples[-1]["members"][0]["device_mb"]["1"] = 10000
    assert observer.converged(samples, limits) is None


def test_four_stage_required():
    samples = [
        dict(
            cycle=i,
            checkpoint=k,
            members=[dict(fd=1, rss=1, device_mb={"0": 10000})],
            allocated_mb={"0": 8000},
            reserved_mb={"0": 9000},
        )
        for i in "ABC"
        for k in ("before_apply", "after_bench", "after_rollback", "after_quiesce")
    ]
    limits = spec.tasks()["BB02"]["oracle"]
    assert observer.converged(samples, limits)
    for key in ("allocated_mb", "reserved_mb", "checkpoint"):
        bad = deepcopy(samples)
        del bad[1][key]
        assert observer.converged(bad, limits) is None
