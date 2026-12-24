"""Offline CLI contracts. Child processes have no inherited lab settings."""

import json
import os
from pathlib import Path
import re
import subprocess
import sys

import pytest
from hsb import quickstart, spec, v3_catalog
from hsb.replay import replay
from adapters.rsinner.memory import allocator_maps

ROOT = spec.ROOT


def cli(*args, ok=True, wrapper=False):
    env = {
        k: v
        for k, v in os.environ.items()
        if not k.startswith(("HSB_", "RSINNER_", "OPEN_RSI_"))
    }
    env["PATH"] = str(Path(sys.executable).parent) + os.pathsep + env["PATH"]
    command = (
        [str(ROOT / "scripts/run_rsinfer.sh")]
        if wrapper
        else [sys.executable, "-m", "hsb"]
    )
    r = subprocess.run(
        [*command, *args],
        cwd=ROOT.parent if wrapper else ROOT,
        env=env,
        text=True,
        capture_output=True,
        timeout=100,
    )
    assert (r.returncode == 0) == ok, (r.stdout, r.stderr)
    return r.stdout if ok else r.stderr


def test_catalog_cli():
    report = cli("validate")
    assert "24 core + 18" in report and "16 Adapter-CI" in report and "90/90" in report
    assert "PASS v3" not in cli("validate", "--v2-only")
    packs = cli("list-packs").splitlines()[1:]
    assert len(packs) == 12
    for line in packs:
        name, count, tracks, description = line.split(maxsplit=3)
        groups = v3_catalog.resolve_pack(name, ROOT)
        assert int(count) == sum(map(len, groups.values())) and tracks and description
    assert "DW01" in cli("render-md", "--task", "DW01")
    assert "BB01" in cli("render-md", "--task", "BB01")


def test_export_blind(tmp_path):
    result = cli("export-blind", "--task", "RS03", "--out", tmp_path)
    bundle = spec.read(tmp_path / "RS03.json")
    digest = bundle.pop("blind_bundle_sha256")
    assert digest == spec.sha(bundle) and f"blind_bundle_sha256={digest}" in result
    assert "acceptance" not in bundle and "ground_truth" not in bundle
    assert "requires RS01" in cli(
        "export-blind", "--task", "DW01", "--out", tmp_path, ok=False
    )
    assert len(list(tmp_path.iterdir())) == 1


def test_score_metrics(tmp_path):
    example = ROOT / "examples/metrics8.json"
    cards = json.loads(cli("score-metrics8", example))
    assert set(cards) == {
        "live_mutation",
        "safety",
        "cold_delivery",
        "autonomous_efficiency",
    }
    assert cards["safety"]["certifiable"] is False
    assert cards["live_mutation"]["coverage"] is None
    assert cards["autonomous_efficiency"]["tokens"] == 600
    path = tmp_path / "metrics.json"
    context = dict(
        rows=[dict(verdict="FAIL_FALSE_POSITIVE")],
        positive_passed=2,
        positive_claimed=4,
        recovery_rates=dict.fromkeys(["R0", "R1", "R2a", "R2b", "R3", "R4"]),
        resource_violations=0,
        traffic_violations=0,
    )
    path.write_text(json.dumps(dict(metrics=spec.read(example), context=context)))
    cards = json.loads(cli("score-metrics8", path))
    assert (
        cards["safety"]["zero_sfs"] is False
        and cards["live_mutation"]["TES_claimed"] == 0.5
    )
    path.write_text("{}")
    assert "expected metrics" in cli("score-metrics8", path, ok=False)


def test_doctor(tmp_path):
    assert "PASS mock" in cli("doctor")
    err = cli(
        "doctor",
        "--engine",
        "rsinner",
        "--rsinner-dir",
        tmp_path,
        "--model",
        tmp_path,
        ok=False,
    )
    assert "RSINNER_DIR" in err and "HSB_MODEL" in err
    err = cli("doctor", "--engine", "redrsi", "--model", tmp_path, ok=False)
    assert "HSB_ROOT_PID" in err and "OPEN_RSI_CONTROL_TOKEN" in err


def test_mock_smoke(tmp_path):
    result = cli(
        "quickstart",
        "--engine",
        "mock",
        "--pack",
        "smoke",
        "--skip-selftest",
        "--out",
        tmp_path,
    )
    assert "REPLAY_RC=0" in result and "pack_passed=True" in result
    assert all(t + "=PASS" in result for t in ("BB01", "BB02", "BB03", "BB04"))


@pytest.mark.parametrize(
    "mode,tasks",
    [
        ("serial", ["BB01", "BB02", "BB03", "BB04"]),
        ("graph", ["GB05", "GB09"]),
    ],
)
def test_rsinner_pipeline(tmp_path, mode, tasks):
    output = cli(
        "quickstart",
        "--engine",
        "rsinner",
        "--mode",
        mode,
        "--dry-run",
        "--out",
        tmp_path,
    )
    pid = int(re.search(r"^READY (\d+)$", output, re.M)[1])
    assert f"HOST_STOPPED pid={pid}" in output and "OBSERVER_READY" in output
    with pytest.raises(ProcessLookupError):
        os.kill(pid, 0)
    assert "REPLAY_RC=0" in output and "pack_passed=True" in output
    run = Path(re.search(r"^RUN_DIR=(.+)$", output, re.M)[1])
    manifest = spec.read(run / "manifest.lock.json")
    assert manifest["trust"] == "mock" and manifest["selected_tasks"] == tasks
    assert manifest["target"]["value"]["root_pid"] == pid
    assert not Path(manifest["target"]["value"]["endpoint"]).parent.exists()
    assert replay(run) == spec.read(run / "scorecard.json")
    log = next(tmp_path.glob("host-*/host.log")).read_text().splitlines()
    assert "health" in log and "apply" in log and "infer" in log
    if mode == "graph":
        assert (
            "snapshot" in log
            and "abort_before_commit" in (run / "evidence.jsonl").read_text()
        )
    else:
        assert "rollback" in log


@pytest.mark.parametrize("mode", ["graph", "serial"])
def test_wrapper_compatible(tmp_path, mode):
    output = cli(
        "--mode",
        mode,
        "--dry-run",
        "--pack",
        "compatible",
        "--out",
        tmp_path,
        wrapper=True,
    )
    assert output.count("=PASS") == 6 and "REPLAY_RC=0" in output


def test_discovery_and_selection(tmp_path):
    err = cli(
        "quickstart",
        "--engine",
        "rsinner",
        "--dry-run",
        "--only",
        "BB01,GB09",
        "--out",
        tmp_path,
        ok=False,
    )
    assert "one task family" in err and not list(tmp_path.iterdir())
    output = cli(
        "--mode", "auto", "--dry-run", "--only", "GB09", "--out", tmp_path, wrapper=True
    )
    assert "graph submission_graph.json" in output and "GB09=PASS" in output


def test_early_host_failure(tmp_path, capsys):
    with pytest.raises(RuntimeError, match="before READY"):
        with quickstart.host(
            [sys.executable, "-c", "print('startup diagnostic')"],
            tmp_path / "host.log",
            False,
        ):
            pytest.fail("failed host accepted")
    output = capsys.readouterr()
    assert "startup diagnostic" in output.err and "HOST_STOPPED" in output.out


def test_teardown_on_error(tmp_path, monkeypatch):
    monkeypatch.setenv("HSB_RSINNER_DB", str(tmp_path / "db"))
    monkeypatch.setenv("HSB_ENDPOINT", str(tmp_path / "unused"))
    monkeypatch.setenv("HSB_ROOT_PID", "0")
    with pytest.raises(RuntimeError, match="judge failed"):
        with quickstart.host("serial", tmp_path / "log", True) as stub:
            raise RuntimeError("judge failed")
    assert stub.process.poll() is not None


def test_signals_stage(tmp_path):
    out = cli("quickstart", "--engine", "agent", "--signals-dir", tmp_path)
    stage = next(tmp_path.glob("stage-*"))
    assert "<tx_id>.receipt" in out and "--launch" in out
    assert "BB01" in (stage / "task.md").read_text()
    assert (
        spec.validate_submission(spec.read(stage / "submission.json"))["mode"]
        == "agent"
    )


def test_template_end_to_end(tmp_path):
    file = ROOT / "adapters/template/submission.json"
    spec.validate_submission(spec.read(file))
    result = cli(
        "run",
        "--target",
        "targets/mock-online.json",
        "--submission",
        file,
        "--pack",
        "smoke",
        "--out",
        tmp_path,
    )
    card = replay(Path(result.splitlines()[0]))
    assert card["pack_passed"] and len(card["tasks"]["BB01"]["T_rollback"]) == 2


def test_allocator_maps():
    rows = [
        dict(device=str(i), allocated_mb=10 + i, reserved_mb=15 + i) for i in range(2)
    ]
    assert allocator_maps(rows)["allocated_mb"] == {"0": 10, "1": 11}
    with pytest.raises(ValueError, match="duplicate"):
        allocator_maps(rows + rows)
