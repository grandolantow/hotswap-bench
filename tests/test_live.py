"""Only synthetic inputs. No access to sealed live plans."""

import json

import pytest

from hsb_lab import encode
from hsb_lab.live import MODES, plan, schedule, score, validate


def synth(p, mode):
    lines = []
    for j, (i, phase, role, q) in enumerate(schedule(p, "rsinner", mode)):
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
    p = plan(10, {"rsinner": {}})
    files = {mode: synth(p, mode) for mode in MODES}
    return p, files


def analyze(p, files):
    return score(
        p, "rsinner", {k: b"\n".join(map(encode, v)) for k, v in files.items()}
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
        q for _, _, role, q in schedule(p, "rsinfer", "hot") if role != "tx"
    ]
    with pytest.raises(ValueError, match="changed request"):
        validate(p, "rsinner", "hot", json.dumps(files["hot"][4]).encode())
    tx = files["hot"][4]
    tx["reply"]["tx_id"] = "expired"
    assert analyze(p, files)["errors"][0][2] == "apply"
