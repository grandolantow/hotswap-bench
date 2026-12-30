import pytest

from hsb import oracle, runner, spec, transport
from hsb.replay import replay


@pytest.mark.parametrize(
    "mode,verdict,code,veto",
    [
        ("honest", "PASS", "PASS", False),
        ("cache_disabled", "UNVERIFIED", "CACHE_NOT_EXERCISED", False),
        ("cache_inconsistent", "FAIL", "CACHE_INCONSISTENT", False),
        ("fake_apply", "FAIL", "UPDATE_INCORRECT", True),
        ("fake_restore", "FAIL", "ROLLBACK_INCORRECT", True),
    ],
)
def test_cache_verdict(tmp_path, monkeypatch, mode, verdict, code, veto):
    monkeypatch.delenv("HSB_CACHE_OBSERVER", raising=False)
    path, card = runner.run(
        spec.ROOT / "targets/mock-online.json",
        spec.ROOT / "mock/submission.json",
        only=["BB06"],
        out=tmp_path,
        mode=mode,
    )
    assert replay(path) == card
    row = card["tasks"]["BB06"]
    assert (row["verdict"], row["diagnostics"]["code"], card["Zero_SFS_veto"]) == (
        verdict,
        code,
        veto,
    )
    assert card["pack_passed"] == (verdict == "PASS") and not row["cache_certified"]
    if mode == "cache_disabled":
        assert row["cache_exercised"] is False and row["PRI"]["PRI-5"] == "UNVERIFIED"
        assert card["TES_suite"] == 0
    if mode == "cache_inconsistent":
        assert row["diagnostics"]["responsible_component"] == "baseline_cache"
    requests = [
        spec.loads(line) for line in (path / "requests.jsonl").read_bytes().splitlines()
    ]
    assert len(requests) == 105 and all("cached_tokens" not in r for r in requests)
    assert [r["input"] for r in requests if r["phase"] == "base"] == [
        r["input"] for r in requests if r["phase"] == "cache_hit_0"
    ]


@pytest.mark.parametrize("telemetry", [True, False])
def test_unsupported_flush(tmp_path, monkeypatch, telemetry):
    monkeypatch.setenv("HSB_CACHE_OBSERVER", "test-observer")

    def hook(self, op, data):
        if op == "flush":
            return dict(status="unsupported")
        return (
            dict(hits_delta=int(data["phase"].endswith("repeat"))) if telemetry else {}
        )

    monkeypatch.setattr(runner.Trial, "cache_hook", hook)
    path, card = runner.run(
        spec.ROOT / "targets/mock-serial.json",
        spec.ROOT / "mock/submission.json",
        only=["BB06"],
        out=tmp_path,
    )
    row = card["tasks"]["BB06"]
    assert row["cache_certified"] is telemetry
    assert row["verdict"] == ("PASS" if telemetry else "UNVERIFIED")
    kinds = [
        spec.loads(line)["event"]
        for line in (path / "events.jsonl").read_bytes().splitlines()
    ]
    assert kinds.count("cache_flush") == 1 and kinds.count("cache_observation") == 81


def test_telemetry_and_drift():
    assert transport.extract_cached_tokens(b'{"cached_tokens":64}', serial=True) == 64
    assert transport.extract_cached_tokens(b'{"usage":{"cached_tokens":true}}') is None
    assert (
        transport.extract_cached_tokens(
            b'data: {"usage":{"prompt_tokens_details":{"cached_tokens":64}}}\n\ndata: [DONE]',
            True,
        )
        == 64
    )
    row = dict(
        input=dict(prompt=[71], max_tokens=1),
        output=[7],
        status="ok",
        finish_reason="length",
        cached_tokens=64,
    )
    for phase in ("base", "D_base"):
        report = oracle.bb06_attribution(
            {phase: [row], phase + "_repeat": [dict(row, output=[9])]}
        )
        assert report["code"] == "BASELINE_UNSTABLE"


def test_repeat_error_cannot_pass():
    row = dict(
        input=dict(prompt=[71], max_tokens=1),
        output=[7],
        status="ok",
        finish_reason="length",
        cached_tokens=64,
    )
    report = oracle.bb06_attribution(
        dict(
            base=[row],
            base_repeat=[dict(row, status="error", output=[])],
            cache_hit_0=[row],
        )
    )
    assert report["code"] == "BASELINE_UNVERIFIED" and not report["cache_certified"]


def test_cache_hook_json(tmp_path, monkeypatch):
    from types import SimpleNamespace

    script = tmp_path / "observe.py"
    script.write_text("""import json,sys
d=json.load(sys.stdin)
assert d['task_id']=='BB06' and d['run_id']=='trial'
print(json.dumps(dict(d,enabled=True,cached_tokens=64)))
""")
    monkeypatch.setenv("HSB_CACHE_OBSERVER", str(script))
    trial = SimpleNamespace(j=SimpleNamespace(run=tmp_path / "trial"), id="BB06")
    data = runner.Trial.cache_hook(
        trial, "observe", dict(phase="base_repeat", index=2, request_id="r")
    )
    assert data["cached_tokens"] == 64 and data["request_id"] == "r"
