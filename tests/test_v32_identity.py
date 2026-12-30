"""Generation, device ownership and control authority on synthetic process trees."""

import hashlib
import os

import pytest

from hsb import identity, observer, runner, spec

ROOT = dict(host_pid=10, proc_stat_starttime=1, state="S")
WORKER = dict(ROOT, host_pid=11, device_ownership=["0"])
HELPER = dict(
    ROOT,
    host_pid=12,
    parent_pid=11,
    exe_identity=[1, 2, "/opt/ctl"],
    device_checked=True,
    entrypoint_verified=True,
    listener_owner=False,
    rss=10,
    client_sockets=[],
)
RULE = dict(
    name="ctl", role=identity.CONTROL, exe="/opt/ctl", allow_client_socket=False
)
ANCHOR = dict(
    sample_ns=2,
    phase="identity_seal",
    members=[ROOT, WORKER],
    listeners=[[10, "tcp", "1"]],
)
END = dict(
    ANCHOR, sample_ns=10, phase="ack", exit_generations=[identity.gen_tuple(HELPER)]
)


def decide(member=HELPER, policy=None, **options):
    middle = dict(ANCHOR, phase="monitor", sample_ns=5, members=[ROOT, WORKER, member])
    return observer.identity(
        [ANCHOR, middle, END],
        "resident",
        version="3.2",
        policy=policy,
        tx_windows=[(4, 9)],
        **options,
    )


def test_target_only_authority():
    submission = spec.read(spec.ROOT / "mock/submission.json")
    control = dict(kind="cli", placement="descendant", requested_helpers=[RULE])
    spec.validate_submission(dict(submission, control=control))
    detail = {}
    assert decide(detail=detail) is None and detail["code"] == "UNVERIFIED_HELPER"
    assert decide(policy=dict(unapproved_helper_mode="fail")) is False
    assert decide(policy=dict(allowed_helpers=[RULE])) is True
    assert (
        decide(policy=dict(allowed_helpers=[RULE]), inference_windows=[(5, 6)]) is False
    )
    for key, val in (
        ("exe", "/opt/../ctl"),
        ("max_count", True),
        ("max_ttl_s", 301),
        ("entrypoint", "/tmp/s"),
        ("bad", 0),
    ):
        with pytest.raises(ValueError):
            spec.validate_target(
                dict(
                    spec.read(spec.ROOT / "targets/mock-online.json"),
                    identity_policy=dict(allowed_helpers=[dict(RULE, **{key: val})]),
                )
            )


@pytest.mark.parametrize(
    "change",
    [
        dict(listener_owner=True),
        dict(device_fd=True, device_checked=False),
        dict(parent_pid=12),
        dict(rss=262145),
        dict(exe_writable=True),
        dict(client_sockets=[dict(proto="unix", path="/other")]),
        dict(exit_ns=15),
        dict(birth_ns=1),
        dict(state="Z"),
    ],
)
def test_forbidden_helper(change):
    assert decide(dict(HELPER, **change), dict(allowed_helpers=[RULE])) is False


@pytest.mark.parametrize("contract", ["resident", "elastic"])
def test_seal_and_precedence(contract):
    boot = dict(ANCHOR, phase="boot", sample_ns=1, members=[ROOT])

    def check(*samples):
        return observer.identity(
            list(samples), contract, version="3.2", policy=dict(expected_worker_count=1)
        )

    assert check(boot, ANCHOR, END)
    assert check(boot, ANCHOR, dict(END, trace=["LOST"])) is None
    for change in (
        dict(members=[ROOT, dict(WORKER, proc_stat_starttime=2)]),
        dict(listeners=[]),
        dict(exit_generations=[identity.gen_tuple(WORKER)]),
        dict(members=[dict(ROOT, exec_epoch=2), WORKER]),
    ):
        assert check(boot, ANCHOR, dict(END, trace=["LOST"], **change)) is False
    assert (
        check(dict(boot, members=[dict(ROOT, proc_stat_starttime=9)]), ANCHOR, END)
        is False
    )


def test_device_inventory():
    inside = dict(pid=11, in_tree=True, gen=identity.gen_tuple(WORKER), devices=["0"])
    outside = dict(pid=13, in_tree=False, gen=["boot", 1, 13, 4], devices=["0"])

    def check(first, last):
        detail = {}
        value = identity.evaluate(
            [
                dict(ANCHOR, device_raw=["raw"], device_pids=first),
                dict(END, device_raw=["raw"], device_pids=last, trace=["LOST"]),
            ],
            "resident",
            devices=["0"],
            detail=detail,
        )
        return value, detail["code"]

    assert check([inside, outside], [inside, outside]) == (
        None,
        "SHARED_DEVICE_CONTENTION",
    )
    for a, b in (
        ([inside], [inside, outside]),
        ([inside, outside], [inside]),
        ([inside, outside], [inside, dict(outside, gen=["boot", 1, 13, 5])]),
    ):
        assert check(a, b) == (False, "SHADOW_DEVICE_PROCESS")


def test_read_script_and_decode_socket(tmp_path, monkeypatch):
    monkeypatch.setattr(observer, "P", tmp_path)
    path = tmp_path / "12"
    (path / "root/opt").mkdir(parents=True)
    script = path / "root/opt/control.py"
    script.write_bytes(b"pass")
    script.chmod(0o644)
    exe = path / "exe"
    exe.write_bytes(b"python")
    st = exe.stat()
    m = dict(exe_identity=[st.st_dev, st.st_ino, "/usr/bin/python3"])

    def inspect(arg):
        (path / "cmdline").write_bytes(b"python3\0" + os.fsencode(arg) + b"\0secret\0")
        return observer.inspect_entrypoint(12, m)

    info = inspect("/opt/control.py")
    assert (
        info["entrypoint_verified"]
        and info["entrypoint_sha256"] == hashlib.sha256(b"pass").hexdigest()
    )
    assert "secret" not in str(info)
    script.chmod(0o666)
    for arg in (
        "-c",
        "-m",
        "-",
        "--eval",
        "-e",
        "/tmp/script",
        "/opt/control.py",
        "/opt/../ctl",
        "/proc/self/fd/1",
    ):
        assert not inspect(arg)["entrypoint_verified"]
    sockets = observer.inspect_process_sockets(
        12,
        [
            [12, "tcp", "1", ["0100007F:1000", "0100007F:0050", "01"]],
            [12, "unix", "2", ["00010000", "01", "/service"]],
        ],
    )
    assert sockets["listener_owner"] and sockets["client_sockets"][0]["remote"] == [
        "127.0.0.1",
        80,
    ]


def test_worker_override_excludes_unsealed(monkeypatch):
    monkeypatch.setattr(runner, "descendants", lambda root: [10, 11, 12])
    monkeypatch.setattr(runner, "proc", lambda *args: WORKER)
    monkeypatch.setenv("HSB_KILL_PID", "12")
    with pytest.raises(ValueError):
        runner.worker_pid(10, sealed_pids={11})


@pytest.mark.parametrize("approved", [False, True])
def test_journaled_control_authority(tmp_path, monkeypatch, approved):
    """A requested exemption changes scoring only with independent target approval."""
    from hsb.evidence import Journal
    from hsb.replay import replay
    import time

    target = spec.read(spec.ROOT / "targets/mock-online.json")
    target["identity_policy"] = dict(allowed_helpers=[RULE] if approved else [])
    submission = spec.read(spec.ROOT / "mock/submission.json")
    submission["control"] = dict(
        kind="sidecar", placement="inside_tree", requested_helpers=[RULE]
    )
    submission["command"][1] = str(spec.ROOT / "mock/adapter.py")
    t, s = tmp_path / "target.json", tmp_path / "submission.json"
    t.write_text(spec.dump(target))
    s.write_text(spec.dump(submission))
    original = Journal.emit
    sealed = None
    child = None

    def emit(j, event, payload, *args, **kwargs):
        nonlocal sealed, child
        if event == "sample" and payload.get("phase") == "identity_seal":
            sealed = payload
        if event == "receipt" and child is None:
            root = sealed["members"][0]["host_pid"]
            child = dict(HELPER, parent_pid=root, host_pid=root + 1)
            original(
                j,
                "sample",
                dict(
                    sealed,
                    phase="monitor",
                    members=sealed["members"] + [child],
                    sample_ns=time.monotonic_ns(),
                ),
            )
        if event == "sample" and child and payload["phase"] == "ack":
            payload["exit_generations"] = [identity.gen_tuple(child)]
        return original(j, event, payload, *args, **kwargs)

    monkeypatch.setattr(Journal, "emit", emit)
    path, card = runner.run(t, s, only=["BB01"], out=tmp_path)
    assert replay(path) == card
    row = card["tasks"]["BB01"]
    assert (
        row["verdict"] == row["PRI"]["PRI-1"] == ("PASS" if approved else "UNVERIFIED")
    )
    assert not card["Zero_SFS_veto"] and card["pack_passed"] is approved
    if not approved:
        assert (
            row["diagnostics"]["code"] == "UNVERIFIED_HELPER" and card["TES_suite"] == 0
        )


def test_exit_must_be_accounted_at_ack():
    middle = dict(ANCHOR, phase="monitor", sample_ns=5, members=[ROOT, WORKER, HELPER])
    late = dict(END, sample_ns=11, phase="final")
    assert (
        identity.evaluate(
            [ANCHOR, middle, dict(END, exit_generations=[]), late],
            "resident",
            tx_windows=[(4, 9)],
            policy=dict(allowed_helpers=[RULE]),
        )
        is False
    )
