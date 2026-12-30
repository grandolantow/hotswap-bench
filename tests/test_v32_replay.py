"""Replay guards for new controls and the locked historical paths."""

import pytest

from hsb import runner, spec, transport
from hsb.replay import check_v3, replay


@pytest.mark.parametrize("version", ["2", "3.0", "3.1"])
def test_locked_version_dispatch(tmp_path, monkeypatch, version):
    original = spec.lock

    def lock(run, *args):
        m, w = original(run, *args)
        if version == "2":
            m.pop("schema_version")
        if version in ("2", "3.0"):
            m.pop("scoring_version")
        else:
            m["scoring_version"] = version
        (run / "manifest.lock.json").write_text(spec.dump(m))
        return m, w

    monkeypatch.setattr(spec, "lock", lock)
    monkeypatch.setenv("HSB_CACHE_OBSERVER", "unused")
    path, card = runner.run(
        spec.ROOT / "targets/mock-online.json",
        spec.ROOT / "mock/submission.json",
        only=["BB06"],
        out=tmp_path,
    )
    assert spec.scoring_version(spec.read(path / "manifest.lock.json")) == version
    assert card["pack_passed"] and "granularity" not in card
    assert "prefix_cache" not in card["tasks"]["BB06"]
    assert b"base_repeat" not in (path / "requests.jsonl").read_bytes()
    assert b"cache_observation" not in (path / "events.jsonl").read_bytes()
    assert spec.dump(replay(path)) + "\n" == (path / "scorecard.json").read_text()


def test_cache_binding(tmp_path, monkeypatch):
    monkeypatch.delenv("HSB_CACHE_OBSERVER", raising=False)
    path, _ = runner.run(
        spec.ROOT / "targets/mock-online.json",
        spec.ROOT / "mock/submission.json",
        only=["BB06"],
        out=tmp_path,
    )
    events = []
    for line in (path / "events.jsonl").read_bytes().splitlines():
        e = spec.loads(line)
        p = spec.read(path / "blobs" / e["payload_sha256"])
        if e["event"] == "request":
            raw = (path / "blobs" / p["raw_stream_digest"]).read_bytes()
            p["cached_tokens"] = transport.extract_cached_tokens(raw)
        events.append((e, p))
    work = dict(
        spec.loads(x) for x in (path / "workload.lock.jsonl").read_bytes().splitlines()
    )

    def check(items):
        check_v3(spec.tasks()["BB06"], work, items, version="3.2")

    check(events)
    for kind in ("cache_flush", "cache_observation"):
        i = next(i for i, (e, p) in enumerate(events) if e["event"] == kind)
        with pytest.raises(ValueError):
            check(events[:i] + events[i + 1 :])
        with pytest.raises(ValueError):
            check(events[: i + 1] + events[i:])
    events[i][1]["request_id"] = "forged"
    with pytest.raises(ValueError, match="cache binding"):
        check(events)


def test_hook_isolation(monkeypatch):
    import sys

    for name in ("HSB_CACHE_OBSERVER", "HSB_COLD_CANDIDATE_CMD"):
        monkeypatch.setenv(name, "private")
    result = runner.hook(
        [
            sys.executable,
            "-c",
            "import os; print([k for k in os.environ if k in ('HSB_CACHE_OBSERVER','HSB_COLD_CANDIDATE_CMD')])",
        ],
        dict(deadline_ms=5000, tx_id="tx", operation="apply"),
        "unused",
        None,
        None,
    )
    assert result.strip() == "[]"
