"""Only synthetic inputs. No access to sealed live plans."""

import json
import subprocess
import sys

import pytest

from hsb_lab import encode
from hsb_lab.live import MODES, plan, schedule, score, validate


def synth(p, mode, engine="engine-a"):
    lines = []
    for j, (i, phase, role, q) in enumerate(schedule(p, engine, mode)):
        if role == "tx":
            reply = {
                "tx_id": q["tx_id"],
                "version": q["target"],
                "status": "applied" if phase == "apply" else "restored",
            }
        else:
            marked = (mode == "coldB" or phase == "during") and role == "target"
            reply = {
                "ok": True,
                "finish_reason": "length",
                "token_ids": [p["token"] if marked else 0] + [1] * 5,
            }
        lines.append(
            {
                "i": i,
                "phase": phase,
                "role": role,
                "request": q,
                "reply": reply,
                "start": 10 * j,
                "end": 10 * j + 1,
                "error": None,
            }
        )
    return lines


def fixture():
    p = plan(10, {"engine-a": {}, "engine-b": {}})
    files = {mode: synth(p, mode) for mode in MODES}
    return p, files


def analyze(p, files):
    return score(
        p, "engine-a", {k: b"\n".join(map(encode, v)) for k, v in files.items()}
    )


def test_exact():
    p, files = fixture()
    card = analyze(p, files)
    assert card["counts"] == {"hot": 120, "coldA": 40, "coldB": 40}
    assert card["reasons"] == {"consistent": 60} and not card["errors"]
    assert all(t["verified_ms"] > t["ack_ms"] for t in card["transactions"])


@pytest.mark.parametrize(
    ("phase", "role", "reason"),
    [
        ("restored", "target", "rollback_mismatch"),
        ("during", "control", "hot_output_mismatch"),
        ("during", "target", "ack_without_target_effect"),
        ("repeat", "control", "unstable_baseline"),
    ],
)
def test_outlier(phase, role, reason):
    p, files = fixture()
    r = next(r for r in files["hot"] if r["phase"] == phase and r["role"] == role)
    r["reply"]["token_ids"][0] = 4000
    card = analyze(p, files)
    assert reason in card["reasons"]
    assert any(t["verified_ms"] is None for t in card["transactions"])


def test_partial():
    p, files = fixture()
    files["hot"] = files["hot"][:-1]
    card = analyze(p, files)
    assert card["errors"] == [["hot", "missing", 1]]
    assert card["reasons"]["missing_or_unacknowledged"] == 1


def test_pair_and_replay():
    p, files = fixture()
    assert [r["request"] for r in files["hot"] if r["role"] != "tx"] == [
        q for _, _, role, q in schedule(p, "engine-b", "hot") if role != "tx"
    ]
    with pytest.raises(ValueError, match="changed request"):
        validate(p, "engine-a", "hot", json.dumps(files["hot"][4]).encode())
    tx = files["hot"][4]
    tx["reply"]["tx_id"] = "expired"
    assert analyze(p, files)["errors"][0][2] == "apply"


@pytest.mark.parametrize(
    "bad", ["", "../other", "x/y", r"x\y", "CON", "a:", ".hidden", "a."]
)
def test_invalid_engine_ids(bad):
    with pytest.raises(ValueError, match="invalid engine"):
        plan(1, {bad: {}})


def test_cli_configured_engines(tmp_path):
    def cli(*args, expected=0):
        result = subprocess.run(
            [sys.executable, "-m", "hsb_lab.live", str(tmp_path), *args],
            check=False,
            capture_output=True,
            text=True,
        )
        assert result.returncode == expected, result.stderr
        return result.stdout.strip()

    names = ["external-runtime.v2", "another_backend", "third-42"]
    config = tmp_path / "inputs.json"
    config.write_bytes(encode({k: {"build": i} for i, k in enumerate(names)}))
    seal = cli("--init", str(config))
    p = json.loads((tmp_path / "private.json").read_bytes())
    # Changes after sealing cannot register a new participant.
    config.write_text('{"late":{}}')
    cli(
        "--plan",
        seal,
        "--engine",
        "late",
        "--mode",
        "hot",
        "--endpoint",
        "invalid",
        expected=2,
    )
    assert not (tmp_path / "late-hot.jsonl").exists()
    inputs = set()
    for name in names:
        for mode in MODES:
            (tmp_path / f"{name}-{mode}.jsonl").write_bytes(
                b"\n".join(map(encode, synth(p, mode, name)))
            )
        args = ["--plan", seal, "--engine", name]
        root = cli(*args).splitlines()[0].removeprefix("ROOT=")
        assert "REPLAY_RC=0" in cli(*args, "--root", root)
        card = json.loads((tmp_path / f"{name}.card.json").read_bytes())
        assert card["engine"] == name and card["reasons"] == {"consistent": 60}
        inputs.add(card["shared_inputs"])
    assert len(inputs) == 1


def test_case_collision():
    with pytest.raises(ValueError, match="collide"):
        plan(1, {"engine": {}, "Engine": {}})


def test_live_cli_dispatch(tmp_path, monkeypatch, capsys):
    import io
    from types import SimpleNamespace

    from hsb_lab import live

    name = "custom-runtime"
    config = tmp_path / "inputs.json"
    config.write_bytes(encode({name: {}}))

    def invoke(*args):
        monkeypatch.setattr(sys, "argv", ["hsb_lab.live", str(tmp_path), *args])
        assert live.main() == 0
        return capsys.readouterr().out.strip()

    seal = invoke("--init", str(config))
    p = json.loads((tmp_path / "private.json").read_bytes())
    args = ["--plan", seal, "--engine", name]

    class Connection:
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            pass

        def settimeout(self, seconds):
            assert seconds > 0

        def connect(self, path):
            assert path == "sample.sock"

        def sendall(self, data):
            self.row = next(responses)
            assert json.loads(data) == self.row["request"]

        def makefile(self, mode):
            return io.BytesIO(encode(self.row["reply"]) + b"\n")

    monkeypatch.setattr(
        live, "socket", SimpleNamespace(AF_UNIX=1, socket=lambda family: Connection())
    )
    for mode in MODES:
        responses = iter(synth(p, mode, name))
        invoke(*args, "--mode", mode, "--endpoint", "sample.sock")
        assert next(responses, None) is None
    root = invoke(*args).splitlines()[0].removeprefix("ROOT=")
    assert "REPLAY_RC=0" in invoke(*args, "--root", root)
