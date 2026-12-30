"""v3.1 regressions. All process, device and graph witnesses are local fixtures."""

import asyncio
import json
import os
from pathlib import Path
import subprocess
import sys
import threading
from types import SimpleNamespace as NS

import pytest

from adapters.lab import Lab
from adapters.rsinner import graph_host, observer as rs
from hsb import gates, observer, oracle, runner, scoring, spec, transport
from hsb.evidence import Journal
from hsb.replay import replay
from mock.execution import unit

ROOT = spec.ROOT
LIMITS = spec.tasks()["BB02"]["oracle"]


def test_linux_mock_never_reads_proc(tmp_path, monkeypatch):
    monkeypatch.setattr(observer, "P", tmp_path)
    monkeypatch.setattr(observer, "proc", lambda *_: pytest.fail("real pid"))
    state = NS(epoch=0, rpc=lambda: dict(pid=1, rss=24, fd=3))
    obs = observer.Observer({}, NS(state=state, listener=None))
    try:
        sample = obs.sample(checkpoint=True)
        assert sample["members"][0]["rss"] == 24
        assert not sample["observer_capabilities"]["proc"]
    finally:
        obs.close()


@pytest.mark.parametrize(
    "rss,mb,passed", [(24, 3, None), (1024, 8, None), (1025, 8, False), (24, 9, False)]
)
def test_noise_floor(rss, mb, passed):
    rows = [
        dict(members=[dict(fd=2, rss=r, device_mb={"0": d})])
        for r, d in zip([0, 8, 16, rss], [0, 1, 2, mb])
    ]
    assert observer.converged(rows, LIMITS) is passed
    assert not observer.converged(rows, dict(LIMITS, rss_monotonic_floor_kib=0))
    assert not observer.converged_report(rows, LIMITS, legacy=True)["passed"]


def child(pid, parent, exe):
    return dict(
        host_pid=pid,
        parent_pid=parent,
        state="S",
        proc_stat_starttime=30,
        exe_identity=[1, 2, exe],
        compiler_verified=True,
        device_checked=True,
        socket_owner=False,
    )


@pytest.mark.parametrize(
    "name",
    [
        "clang-19",
        "gcc",
        "g++",
        "cc1",
        "cc1plus",
        "ld",
        "ld.lld",
        "as",
        "llc",
        "opt",
        "bisheng",
        "ccec",
        "atc",
        "collect2",
        "lto-wrapper",
        "lld",
        "ld.bfd",
        "ld.gold",
        "bishengir-compile",
        "bishengir-opt",
        "aarch64-linux-gnu-ld.bfd",
        "aarch64-linux-gnu-g++-12",
    ],
)
def test_helper_tree(name):
    worker = dict(host_pid=1, state="S", proc_stat_starttime=1)
    a = child(2, 1, "/usr/bin/gcc")
    b = child(3, 2, "/usr/bin/" + name)
    start = dict(members=[worker], sample_ns=0)
    active = dict(members=[worker, b, a], sample_ns=1)
    seal = dict(start, phase="identity_seal", sample_ns=7_000_000_000, exits=[2, 3])
    assert observer.identity([start, active, seal], "resident")
    for change in [
        dict(parent_pid=3),
        dict(device_checked=False),
        dict(socket_owner=True),
        dict(compiler_verified=False),
        dict(exe_identity=[1, 2, "/tmp/gcc"]),
    ]:
        detail = {}
        bad = dict(active, members=[worker, a, dict(b, **change)])
        assert not observer.identity([start, bad, seal], "resident", detail=detail)
        assert detail["pid"] == 3 and detail["reason"] and detail["exe"]
    assert not observer.identity(
        [
            start,
            active,
            dict(active, sample_ns=31_000_000_000),
            dict(seal, sample_ns=32_000_000_000),
        ],
        "resident",
    )
    assert not observer.identity(
        [start, dict(seal, members=[dict(worker, proc_stat_starttime=2)])], "resident"
    )


def test_drain_and_fd_fallback(tmp_path, monkeypatch):
    monkeypatch.setattr(observer, "P", tmp_path)
    proc = tmp_path / "9"
    (proc / "fd").mkdir(parents=True)
    (proc / "status").write_text("Name: clang\nNSpid:\t1234\t9\n")
    assert observer.outer_pid(9) == 1234 and observer.no_device_fds(9)
    assert observer.outer_pid(123) == 123
    for name in ("davinci0", "nvidiactl", "devmm_svm", "hisi_hdc"):
        fd = proc / "fd/1"
        fd.symlink_to("/dev/" + name)
        assert not observer.no_device_fds(9)
        fd.unlink()
    assert not observer.no_device_fds(99)
    samples = iter([dict(members=[child(9, 1, "/usr/bin/clang")]), dict(members=[])])
    obs = NS(
        samples=[],
        stop=NS(wait=lambda _: None),
        discover=lambda: None,
        sample=lambda: next(samples),
    )
    observer.Observer.drain_compilers(obs)
    assert len(obs.samples) == 2


def test_mode_fallback_and_multiline(monkeypatch):
    monkeypatch.setattr(observer, "_poll", threading.local())

    def output(args, **kw):
        return "no PID table" if "-t" in args else "| 2  0 | 1234 | python | 96 MiB |"

    monkeypatch.setattr(observer.subprocess, "check_output", output)
    assert observer.npu(["2"])[0] == {1234: {"2.0": 96}}
    assert observer._poll.modes == ("info",)
    monkeypatch.setattr(
        observer.subprocess,
        "check_output",
        lambda *_a, **_kw: (
            "NPU ID : 2\nProcess ID : 1234\nProcess Name : python\nProcess memory(MiB) : 98\nProcess id: 16 Process Memory : 120 MB"
        ),
    )
    assert observer._query(["2"], "proc")[0] == {1234: {"2": 98}, 16: {"2": 120}}


def checkpoints():
    return [
        dict(
            cycle=c,
            checkpoint=k,
            members=[dict(fd=2, rss=1, device_mb={})],
            allocated_mb={"0": 1, "1": 2},
            reserved_mb={"0": 3, "1": 4},
        )
        for c in "ABC"
        for k in ("before_apply", "after_bench", "after_rollback", "after_quiesce")
    ]


def test_allocator_fallback_and_missing_cells():
    rows = checkpoints()

    def report():
        return observer.converged_report(rows, LIMITS, devices=["0", "1"])

    assert report()["status"] == "UNVERIFIED"
    assert report()["passed"] is None
    assert report()["device_telemetry_source"] == "HSB_MEMORY_OBSERVER"
    rows[-1]["reserved_mb"]["1"] = 500
    assert report()["status"] == "FAIL"
    for row in rows:
        row["members"][0]["device_mb"] = {"0": 4, "1": 5}
    del rows[6]["reserved_mb"]["1"]
    assert report()["status"] == "FAIL"
    rows[-1]["reserved_mb"]["1"] = 4
    r = report()
    assert r["status"] == "UNVERIFIED"
    assert r["missing_telemetry"] == [
        dict(
            metric="reserved_mb",
            device="1",
            cycle="B",
            checkpoint="after_rollback",
            error=None,
        )
    ]
    for row in rows:
        del row["allocated_mb"], row["reserved_mb"], row["members"][0]["device_mb"]
    assert report()["status"] == "UNVERIFIED"
    assert len(report()["missing_telemetry"]) == 72


def test_memory_hook_nonexecutable_and_failure(tmp_path, monkeypatch):
    hook = tmp_path / "memory.py"
    monkeypatch.setenv("HSB_MEMORY_OBSERVER", str(hook))
    events = []
    trial = NS(
        id="BB02",
        server=None,
        obs=NS(sample=lambda **kw: dict(members=[])),
        j=NS(emit=lambda k, v: events.append(v)),
    )
    hook.write_text('print(\'{"allocated_mb":{"1":2},"reserved_mb":{"1":4}}\')')
    runner.Trial.checkpoint(trial, "B", "after_bench")
    assert events[-1]["reserved_mb"] == {"1": 4}
    hook.write_text("raise SystemExit(8)")
    runner.Trial.checkpoint(trial, "B", "after_bench")
    assert events[-1]["telemetry_source"] == "HSB_MEMORY_OBSERVER"
    assert events[-1]["telemetry_error"]["type"] == "CalledProcessError"


def lab(task):
    obj = Lab.__new__(Lab)
    obj.task = task
    obj.op = dict(
        tx_id="tx",
        candidate_digest=spec.sha("source"),
        intent=dict(challenge="nonce"),
        task_id=task,
    )
    obj.phase = "replay" if task == "GB07" else "runtime"
    obj.prior = {}
    obj.save = lambda **kw: setattr(obj, "prior", kw)
    obj.stage = "arm"
    return obj


def test_banks_arm_and_actual_rank(tmp_path, monkeypatch, capsys):
    obj = lab("GB13")
    script = tmp_path / "snapshot.py"
    monkeypatch.setenv("HSB_RSINNER_SNAPSHOT", str(script))
    monkeypatch.setenv("HSB_RSINNER_DB", "stub")
    events = []
    monkeypatch.setattr(rs, "read_db", lambda *_: ("base", 2, 0, len(events), events))
    rows = [
        dict(
            rank=i,
            version="base",
            pending=False,
            tx="t",
            banks=2,
            bank_ids=["old", "base"],
        )
        for i in range(2)
    ]
    script.write_text(f"print({json.dumps(rows)!r})")
    rs.observe(obj)
    assert obj.prior["initial_banks"]["0"]["count"] == 2
    obj.stage = "active"
    events.extend(
        [
            ("t", "apply", dict(base="base", target="new")),
            (
                "t",
                "worker_failure",
                dict(
                    operation="activate",
                    workers=[dict(rows[0], version="new"), dict(rows[1], error="bad")],
                ),
            ),
            ("t", "abort", dict(workers=rows)),
            ("t", "aborted", {}),
        ]
    )
    rows[1]["bank_ids"] = ["new", "base"]
    script.write_text(f"print({json.dumps(rows)!r})")
    rs.observe(obj)
    votes = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    assert [v["rank"] for v in votes if v["scope"] == "bank_pollution"] == [1]
    assert obj.prior["bank_changes"] == {"1": "new_bank"}


def test_execution_units_and_scopes(tmp_path, monkeypatch, capsys):
    obj = lab("GB07")
    ids = {"A": ["probe"], "restoreA": ["restore"]}
    rows = [
        dict(
            rank=i,
            tx="tx",
            version="base",
            pending=False,
            marks={"a": 0},
            replays=0,
            python_calls={"attention": 12},
        )
        for i in range(2)
    ]
    events = []
    monkeypatch.setenv("HSB_RSINNER_DB", "stub")
    script = tmp_path / "snap.py"
    monkeypatch.setenv("HSB_RSINNER_SNAPSHOT", str(script))
    monkeypatch.setattr(
        rs, "read_db", lambda *_: (rows[0]["version"], 2, 0, len(events), events)
    )
    for stage in ("arm", "post_apply", "active", "restored"):
        obj.stage = stage
        if stage == "post_apply":
            events.extend(
                [
                    ("tx", "apply", dict(base="base", target="new")),
                    ("tx", "materialize", dict(workers=rows)),
                    ("tx", "committed", {}),
                    (
                        "tx",
                        "canary",
                        dict(
                            verdict=dict(
                                ok=True,
                                samples=[
                                    dict(
                                        batch=1,
                                        ranks=[
                                            dict(r, buckets=[1] * 3, hits={"a": 1})
                                            for r in rows
                                        ],
                                    )
                                ],
                            )
                        ),
                    ),
                ]
            )
        for i, row in enumerate(rows):
            row["version"] = "new" if stage in ("post_apply", "active") else "base"
            row.pop("execution", None)
            if stage == "active":
                row.update(marks={"new": 640}, replays=4)
            if stage == "restored":
                events.append(
                    ("tx", "execution", dict(unit(obj.op, stage, i, ids), stage=stage))
                )
            elif stage != "post_apply":
                row["execution"] = unit(obj.op, stage, i, ids)
        script.write_text(f"print({json.dumps(rows)!r})")
        rs.observe(obj)
    votes = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    records = [(v["stage"], v) for v in votes if v["scope"] == "execution"]
    scopes = {
        i: {v["scope"] for v in votes if v["rank"] == i and v["scope"] != "execution"}
        for i in range(2)
    }
    required = spec.tasks()["GB07"]["oracle"]["proof"]
    assert len(records) == 6 and all(s == set(required) for s in scopes.values())
    assert gates.execution(obj.op, records, scopes, required, ids, 2) is None
    assert [r["snapshot_replays"] for stage, r in records if stage == "active"] == [
        4,
        4,
    ]
    obj.emit_execution(0, dict(installed_artifact="bad"))
    assert capsys.readouterr().out == ""


def test_request_id_precedes_dispatch(monkeypatch):
    seen = []
    link = NS(fenced=False, bind_request_id=seen.append)
    host = graph_host.Host(link, None, lambda *_: [[1]])

    def infer(endpoint, data, channel):
        return json.dumps(asyncio.run(host.handle(data))).encode()

    monkeypatch.setattr(transport, "unix", infer)
    r = transport.infer(
        dict(transport="resident_serial", endpoint="/fake"),
        dict(prompt=[71], seed=1, stream=False, max_tokens=1),
        "A",
    )
    assert seen == [r["request_id"]]


def test_probe_and_nonexclusive_diagnostics():
    assert oracle.first_diff([1], [1, 2]) == 1
    assert oracle.first_diff([1], [1]) is None
    assert oracle.compare_probe([42, 3], [7, 2], 42, [42, 2]) == dict(
        first_diff_index=1, target_first_token_hit=True, same_as_before=False
    )

    def row(prompt, tokens):
        return dict(
            input=dict(prompt=[prompt], max_tokens=2),
            output=tokens,
            status="ok",
            finish_reason="length",
        )

    base = [row(71, [7, 2]), row(72, [7, 2])]
    groups = dict(
        base=base,
        warmup=base[:1],
        A=[base[0], row(72, [7, 3])],
        restoreA=[row(71, [42, 2])],
    )
    sub = dict(
        A=(dict(tx_id="a", operation="apply", intent={"token_id": 42}), 0),
        restoreA=(dict(tx_id="r", operation="rollback", intent={}), 1),
    )

    def diagnose():
        return scoring.diagnostics(
            "BB01", groups, sub, {"a": (dict(tx_id="a", status="applied"), 1)}, {}
        )

    diag = diagnose()
    assert set(diag["attribution"]) == {
        "ack_without_target_effect",
        "control_prompt_corrupted",
        "rollback_residual_suspected",
    }
    assert diag["same_as_before"] and diag["probes"][1]["first_diff_index"] == 1
    groups["warmup"] = [row(71, [8, 2])]
    assert diagnose()["baseline"] == "unstable_baseline"
    assert "ack_without_target_effect" not in diagnose()["attribution"]


def cli(*args):
    return subprocess.run(
        [sys.executable, "-m", "hsb", *args],
        cwd=ROOT,
        text=True,
        capture_output=True,
        env={k: v for k, v in os.environ.items() if not k.startswith("HSB_")},
        timeout=45,
    )


def test_cli_empty_failed_and_tampered(tmp_path):
    args = [
        "run",
        "--target",
        "targets/mock-online.json",
        "--submission",
        "mock/submission.json",
        "--out",
        tmp_path,
        "--only",
    ]
    empty = cli(*args, "BB01", "--submission", "adapters/rsinner/submission_graph.json")
    assert empty.returncode == 3 and "NO_EXECUTION" in empty.stdout
    assert cli("replay", empty.stdout.splitlines()[0]).returncode == 3
    failed = cli(*args, "GB07")
    assert failed.returncode == 1, failed.stderr
    path, raw = failed.stdout.splitlines()
    card = json.loads(raw)
    assert (
        card["execution_complete"]
        and card["integrity_verified"]
        and card["Zero_SFS_veto"]
    )
    assert not card["pack_passed"] and not card["certifiable"]
    diag = card["tasks"]["GB07"]["diagnostics"]
    assert (
        diag["code"] == "MISSING_EXECUTION_EVIDENCE"
        and diag["responsible_component"] == "observer_contract"
    )
    assert diag["missing_scopes"] == [
        dict(rank=0, scope=scope) for scope in spec.tasks()["GB07"]["oracle"]["proof"]
    ]
    assert len(diag["missing_units"]) == 3
    assert cli("replay", path).returncode == 0
    assert cli("replay", path, "--require-pass").returncode == 1
    index = Path(path) / "events.jsonl"
    index.chmod(0o600)
    index.write_text("bad")
    assert cli("replay", path).returncode == 2
    assert cli("replay", path, "--bad-argument").returncode == 2


@pytest.mark.parametrize("version", ["2.1", "2.2", 3])
def test_sealed_no_execution(tmp_path, version):
    root = tmp_path / "empty"
    root.mkdir()
    manifest, _ = spec.lock(
        root,
        [spec.tasks()["BB01"]],
        spec.read(ROOT / "targets/mock-online.json"),
        spec.read(ROOT / "mock/submission.json"),
        "smoke",
    )
    manifest["schema_version"] = version
    (root / "manifest.lock.json").write_text(spec.dump(manifest))
    Journal(root, manifest).seal()
    card = replay(root)
    assert card["status"] == "NO_EXECUTION" and not card["execution_complete"]


def test_catalog_and_script_paths():
    spec.validate()
    assert all("\\" not in k for k in spec.read(ROOT / "catalog.json"))
    assert spec.script_command("dir/no bits.py") == [sys.executable, "dir/no bits.py"]
    assert spec.script_command("observer") == ["observer"]


def test_missing_provider_preflight_before_launch(tmp_path):
    result = cli(
        "run",
        "--target",
        "targets/linux-ascend-serial.json",
        "--submission",
        "adapters/rsinner/submission_graph.json",
        "--only",
        "GB07",
        "--out",
        tmp_path,
    )
    assert result.returncode == 3
    assert json.loads(result.stderr)["status"] == "MISSING_OBSERVER_CAPABILITY"
    assert not list(tmp_path.iterdir())


def test_cli_success_and_nonexecutable_observer(tmp_path, monkeypatch):
    hook = tmp_path / "observer.py"
    hook.write_text("import sys, json\njson.load(sys.stdin)\n")
    monkeypatch.setenv("HSB_OBSERVER", str(hook))
    path, card = runner.run(
        ROOT / "targets/mock-online.json",
        ROOT / "mock/submission.json",
        only=["GB07"],
        out=tmp_path,
    )
    assert card["executed_trials"] == 1 and card["Zero_SFS_veto"]
    assert cli("replay", path).returncode == 0
    result = cli(
        "run",
        "--target",
        "targets/mock-online.json",
        "--submission",
        "mock/submission.json",
        "--only",
        "BB01",
        "--out",
        tmp_path,
    )
    assert (
        result.returncode == 0
        and cli("replay", result.stdout.splitlines()[0], "--require-pass").returncode
        == 0
    )


def test_fd_noise_override():
    rows = [dict(members=[dict(fd=i, rss=1, device_mb={"0": 1})]) for i in range(4)]
    assert observer.converged(rows, LIMITS) is False
    assert observer.converged(rows, dict(LIMITS, fd_monotonic_floor=3)) is True


def complete_memory():
    samples = checkpoints()
    for s in samples:
        s["members"][0]["device_mb"] = {"0.0": 10, "0.1": 11, "1.0": 12}
    return samples


@pytest.mark.parametrize("source", ["mock", "HSB_MEMORY_OBSERVER"])
@pytest.mark.parametrize("metric", ["device_mb", "allocated_mb", "reserved_mb"])
@pytest.mark.parametrize("step", [1, 2, 3])
def test_device_slow_leak_priority(metric, source, step):
    samples = complete_memory()
    key = "0.1" if metric == "device_mb" else "0"
    for i, row in enumerate(samples):
        row["telemetry_source"] = source
        table = row["members"][0] if metric == "device_mb" else row
        table[metric][key] += step * ((i + 1) // 4)
        row["members"][0]["rss"] += 8 * ((i + 1) // 4)
    result = observer.converged_report(samples, LIMITS, devices=["0", "1"])
    assert result["rss_kib"]["passed"]
    assert result["passed"] is (False if step > 2 else None)
    reports = result[metric]["per_device"] if metric == "device_mb" else result[metric]
    assert reports[key]["reason"] == (
        "monotonic_growth" if step > 2 else "sub_floor_monotonic_growth"
    )


def test_per_table_device_coverage_and_leak_priority():
    samples = complete_memory()
    for i, row in enumerate(samples):
        row["members"][0]["rss"] += 8 * ((i + 1) // 4)

    def score():
        return observer.converged_report(samples, LIMITS, devices=["0", "1"])

    assert score()["passed"] is True
    del samples[2]["members"][0]["device_mb"]["0.1"]
    assert score()["passed"] is None
    assert score()["missing_telemetry"][0]["device"] == "0.1"
    samples[-1]["members"][0]["device_mb"]["1.0"] += 500
    assert score()["passed"] is False
    samples = complete_memory()
    for s in samples:
        del s["allocated_mb"]["1"]
    assert score()["passed"] is None
    assert len(score()["missing_telemetry"]) == 12


def test_multichip_proc_and_better_info(monkeypatch):
    monkeypatch.setattr(observer, "_poll", threading.local())

    def command(cmd, **kw):
        if "-t" not in cmd:
            return "| 0  0 | 11 | py | 21 MB |\n| 1 0 | 12 | py | 20 MiB |"
        if cmd[-1] == "1":
            return "no device users"
        return "NPU ID: 0\nChip ID: 0\nProcess id: 11\nProcess memory(MB): 21\nChip ID: 1\nProcess id: 11\nProcess memory(MiB): 34"

    monkeypatch.setattr(observer.subprocess, "check_output", command)
    assert observer._query(["0"], "proc")[0] == {11: {"0.0": 21, "0.1": 34}}
    assert observer.npu(["0", "1"])[0][12] == {"1.0": 20}
    assert observer._poll.modes == ("info",)


def test_discovery_race_and_pid_collision(tmp_path, monkeypatch):
    monkeypatch.setattr(observer, "P", tmp_path)
    monkeypatch.delattr(observer.os, "pidfd_open", raising=False)
    (tmp_path / "9/fd").mkdir(parents=True)
    (tmp_path / "9/status").write_text("NSpid:\t1234\t9\n")
    monkeypatch.setattr(observer, "descendants", lambda root: [9])
    monkeypatch.setattr(
        observer, "proc", lambda pid, dev: dict(host_pid=pid, device_mb=dev)
    )
    obs = observer.Observer(
        dict(root_pid=9, endpoint="/sock"),
        None,
        NS(snapshot=({1234: {"0": 34}, 9: {"0": 44}}, [], 0)),
    )
    try:
        obs.discovery = ([9], [], 1)

        def advance():
            obs.discovery = ([9], [], 3)
            return 2

        with monkeypatch.context() as mp:
            mp.setattr(observer.time, "monotonic_ns", advance)
            sample = obs.sample()
        assert sample["discovery_ns"] <= sample["sample_ns"] == 2
        assert sample["members"][0]["device_mb"] == {}
        (tmp_path / "9/fd/1").symlink_to("/dev/devmm_svm")
        assert obs.sample()["members"][0]["device_mb"] == {"0": 34}
    finally:
        obs.close()


def test_transient_fd_close_and_disappearing_process(tmp_path, monkeypatch):
    monkeypatch.setattr(observer, "P", tmp_path)
    directory = tmp_path / "9/fd"
    directory.mkdir(parents=True)
    (directory / "1").touch()

    def gone(path):
        raise FileNotFoundError

    monkeypatch.setattr(observer.os, "readlink", gone)
    assert observer.no_device_fds(9)

    def exited(path):
        path.unlink()
        directory.rmdir()
        raise FileNotFoundError

    monkeypatch.setattr(observer.os, "readlink", exited)
    assert not observer.no_device_fds(9)


@pytest.mark.parametrize(
    "endpoint,protocol", [("/sock", "tcp"), ("http://host", "unix")]
)
def test_helper_other_socket_protocol(tmp_path, monkeypatch, endpoint, protocol):
    monkeypatch.setattr(observer, "P", tmp_path)
    monkeypatch.setattr(observer, "descendants", lambda _: [9])
    (tmp_path / "9/fd").mkdir(parents=True)
    (tmp_path / "9/fd/1").symlink_to("socket:[777]")
    (tmp_path / "net").mkdir()
    data = (
        "0: local remote 01 a b c d e 777" if protocol == "tcp" else "0: 2 0 0 1 03 777"
    )
    (tmp_path / "net" / protocol).write_text("header\n" + data + "\n")
    obs = NS(target=dict(root_pid=9, endpoint=endpoint))
    observer.Observer.discover(obs)
    assert obs.discovery[1][0][:3] == [9, protocol, "777"]


@pytest.mark.parametrize("trace", [True, False])
def test_verified_zombie_and_late_exit_sample(trace):
    worker = dict(host_pid=1, state="S")
    start = dict(members=[worker], sample_ns=1)
    helper = child(2, 1, "/usr/bin/collect2")
    active = dict(members=[worker, helper], sample_ns=2)
    zombie = dict(
        members=[worker, dict(host_pid=2, state="Z", proc_stat_starttime=30)],
        sample_ns=3,
    )
    end = dict(start, phase="identity_seal", sample_ns=32_000_000_000)
    end.update(dict(trace=["sched_process_exit: pid=2"]) if trace else dict(exits=[2]))
    assert observer.identity([start, active, zombie, end], "resident")
    assert not observer.identity([start, zombie, end], "resident")
    assert not observer.identity(
        [start, active, dict(zombie, phase="identity_seal"), end], "resident"
    )
    zombie["members"][1]["proc_stat_starttime"] = 31
    assert not observer.identity([start, active, zombie, end], "resident")


@pytest.mark.parametrize("field", ["tx", "challenge", "candidate_digest"])
def test_no_synthetic_binding(field, capsys):
    obj = lab("GB07")
    evidence = unit(obj.op, "arm", 0, {})
    del evidence[field]
    obj.emit_execution(0, evidence)
    rs.execution_units(
        obj, [], [("tx", "execution", dict(stage="arm", workers=[None, {}, evidence]))]
    )
    assert not capsys.readouterr().out


@pytest.mark.parametrize(
    "after",
    [{"a": 2, "b": 2}, {"a": 1}, {"a": 1, "b": 3, "c": 0}, {"a": True, "b": 3}, {}],
)
def test_python_site_drift(after):
    assert not rs.python_unchanged({"a": 1, "b": 3}, after)


@pytest.mark.parametrize("stage", ["active", "restored"])
@pytest.mark.parametrize(
    "change",
    [dict(request_id="other"), dict(batch_id="conflict"), dict(snapshot_replays=3)],
)
def test_tp_binding_and_replay_delta(stage, change):
    obj = lab("GB07")
    ids = {"A": ["probe", "other"], "restoreA": ["restore", "other"]}
    records = [
        (s, unit(obj.op, s, i, ids))
        for i in range(2)
        for s in ("arm", "active", "restored")
    ]
    next(r for s, r in records if s == stage and r["rank"] == 1).update(change)
    args = (obj.op, records, {0: {"marker"}, 1: {"marker"}}, ["marker"], ids, 2)
    assert gates.execution(*args)
    assert gates.execution(*args, v30=True) is None


@pytest.mark.parametrize(
    "damage",
    [
        "none",
        "pollution",
        "missing_bank",
        "missing_rank",
        "missing_abort",
        "partial_canary",
    ],
)
def test_second_abort_requires_all_ranks(damage, capsys):
    obj = lab("GB13")
    obj.stage = "active"
    obj.prior = dict(
        base="base", initial_banks={str(i): dict(count=1, ids=None) for i in range(2)}
    )
    events = []
    candidates = []
    for tx in ("first", "second"):
        rows = [
            dict(rank=i, version="base", pending=False, banks=1, tx=tx)
            for i in range(2)
        ]
        sample = [dict(row) for row in rows]
        group = dict(
            apply=dict(target="new"),
            aborted={},
            worker_failure=dict(
                operation="activate",
                workers=[dict(rows[0], version="new"), dict(rows[1], error="bad")],
            ),
        )
        candidates.append((tx, group))
        if tx == "second":
            if damage == "pollution":
                sample[1]["banks"] = 2
            if damage == "missing_bank":
                del sample[1]["banks"]
            if damage == "missing_rank":
                rows.pop()
            if damage == "missing_abort":
                del group["aborted"]
            if damage == "partial_canary":
                sample.pop()
        events.extend(
            [
                (tx, "abort", dict(workers=rows)),
                (
                    tx,
                    "canary",
                    dict(verdict=dict(ok=True, samples=[dict(ranks=sample)])),
                ),
            ]
        )
    rs.observe_aborts(obj, candidates, events, [], {0, 1}, "base", 0)
    votes = [json.loads(line) for line in capsys.readouterr().out.splitlines()]

    def ranks(scope):
        return {v["rank"] for v in votes if v["scope"] == scope}

    if damage == "pollution":
        assert ranks("bank_pollution") == {1}
    elif damage == "none":
        assert ranks("converged") == {0, 1}
    else:
        assert not ranks("converged") and obj.prior["incomplete_aborts"] == ["second"]


def test_telemetry_atomic_update(tmp_path, monkeypatch):
    hook = tmp_path / "observer.py"
    hook.write_text('print(\'{"allocated_mb":{"0":1},"reserved_mb":2}\')')
    monkeypatch.setenv("HSB_MEMORY_OBSERVER", str(hook))
    events = []
    trial = NS(
        id="GB11",
        server=None,
        obs=NS(sample=lambda **kw: dict(members=[])),
        j=NS(emit=lambda k, v: events.append(v)),
    )
    runner.Trial.checkpoint(trial, "A", "before_apply")
    assert events[-1]["telemetry_error"]["type"] == "ValueError"
    assert not {"allocated_mb", "reserved_mb"} & events[-1].keys()


def test_preflight_errors(tmp_path):
    result = cli(
        "quickstart", "--engine", "rsinner", "--rsinner-dir", tmp_path, "--dry-run"
    )
    assert result.returncode == 3 and "rsinner sources" in result.stderr
    result = cli(
        "run",
        "--target",
        "targets/linux-ascend-online.json",
        "--submission",
        "mock/submission.json",
        "--only",
        "BB01",
        "--out",
        tmp_path,
    )
    assert result.returncode == 3 and "HSB_ROOT_PID" in result.stderr


def test_fenced_first_submit_and_version(tmp_path, monkeypatch):
    def fail(*args):
        raise RuntimeError("fenced")

    monkeypatch.setattr(runner, "hook", fail)
    path, card = runner.run(
        ROOT / "targets/mock-online.json",
        ROOT / "mock/submission.json",
        out=tmp_path,
        only=["BB02"],
    )
    assert not card["execution_complete"] and card["executed_trials"] == 1
    m = spec.read(path / "manifest.lock.json")
    assert m.pop("scoring_version") == "3.2"
    assert spec.scoring_version(m) == "3.0"
    samples = [dict(members=[dict(fd=1, rss=1, device_mb={"0": i})]) for i in range(4)]
    assert observer.converged_report(samples, LIMITS, v30=True)["passed"] is False
    assert observer.converged_report(samples, LIMITS)["passed"] is None


def test_persistence_and_identity_diagnostics():
    def row(tokens):
        return dict(
            input=dict(prompt=[71], max_tokens=2),
            output=tokens,
            status="ok",
            finish_reason="length",
        )

    groups = dict(base=[row([7, 2])], A=[row([42, 3])], persistent=[row([42, 4])])
    op = dict(tx_id="tx", operation="apply", intent={"token_id": 42})
    report = scoring.diagnostics(
        "BB01",
        groups,
        {"A": (op, 0)},
        {"tx": (dict(tx_id="tx", status="applied"), 1)},
        dict(identity_detail=dict(reason="identity_unverified")),
    )
    assert report["responsible_component"] == "observer_contract"
    assert report["phase"] == ["persistent"] and report["first_diff_index"] == 1
    assert (
        report["target_first_token_hit"]
        and "ack_without_target_effect" not in report["attribution"]
    )


@pytest.mark.parametrize("complete", [False, True])
def test_judge_requires_all_converged_ranks(tmp_path, monkeypatch, complete):
    hook = tmp_path / "votes.py"
    hook.write_text(f"""import sys
sys.path.insert(0,{str(ROOT)!r})
from adapters.lab import Lab
lab=Lab()
if lab.stage=='active':
    lab.emit('rank_active',0)
    lab.emit('rank_failed',1)
    lab.emit('converged',0)
    if {complete}:
        lab.emit('converged',1)
""")
    monkeypatch.setenv("HSB_OBSERVER", str(hook))
    target = tmp_path / "target.json"
    target.write_text(
        spec.dump(
            dict(spec.read(ROOT / "targets/mock-online.json"), devices=["0", "1"])
        )
    )
    path, card = runner.run(
        target, ROOT / "mock/submission.json", out=tmp_path, only=["GB13"]
    )
    assert card["pack_passed"] is complete
    if not complete:
        assert (
            "partial activation without convergence" in card["tasks"]["GB13"]["errors"]
        )
        # Exercise the same provider under the unmarked 3.0 replay contract.
        lock = spec.lock

        def old_lock(root, *args):
            manifest, work = lock(root, *args)
            del manifest["scoring_version"]
            (root / "manifest.lock.json").write_text(spec.dump(manifest))
            return manifest, work

        monkeypatch.setattr(spec, "lock", old_lock)
        old, _ = runner.run(
            target, ROOT / "mock/submission.json", out=tmp_path, only=["GB13"]
        )
        assert replay(old)["pack_passed"]


def test_npu_smi_950dt_5col_container_pid(monkeypatch):
    sample_out = (
        "| NPU ID | Process id | Process name | Process memory(MB) | Process id in container |\n"
        "| 0      | 39255      | VLLMWorker   | 309                | 42                      |\n"
        "| 1      | 42         | OtherHostJob | 9999               | NA                      |\n"
    )
    monkeypatch.setattr(
        observer.subprocess, "check_output", lambda *a, **kw: sample_out
    )
    usage, raw = observer._query(["0", "1"], "info")
    assert usage[39255] == {"0": 309}
    assert usage[42] == {"1": 9999}
    assert usage[("container", 42)] == {"0": 309}
    assert raw == [sample_out]
    # Inside container (has_container=True), PID 42 maps to device 0 (309 MB), not host PID 42 (9999 MB).
    obs = observer.Observer(
        dict(
            root_pid=42,
            devices=["0", "1"],
            observer="linux_ascend",
            endpoint="/tmp/t.sock",
        ),
        None,
    )
    obs.discovery = ([42], [], 1)
    obs.poller = NS(snapshot=(usage, raw, 1))
    monkeypatch.setattr(observer, "no_device_fds", lambda p: False)
    monkeypatch.setattr(
        observer, "proc", lambda pid, dev: dict(host_pid=pid, device_mb=dev, exe_identity="python")
    )
    monkeypatch.setattr(observer, "compiler", lambda r: False)
    snap = obs.sample()
    assert snap["members"][0]["device_mb"] == {"0": 309}


def test_compiler_file_uses_proc_exe_for_containerized_pid(tmp_path, monkeypatch):
    # Binary lives in container mount namespace (/proc/<pid>/exe), absent on host path.
    fake_proc = tmp_path / "proc"
    (fake_proc / "577813").mkdir(parents=True)
    exe = fake_proc / "577813" / "exe"
    exe.write_bytes(b"elf")
    st = exe.stat()
    monkeypatch.setattr(observer, "P", fake_proc)
    monkeypatch.setattr(
        observer.os,
        "stat",
        lambda p: NS(st_dev=st.st_dev, st_ino=st.st_ino, st_uid=0, st_mode=0o100755)
        if str(p) == str(exe)
        else (_ for _ in ()).throw(FileNotFoundError(p)),
    )
    ident = [st.st_dev, st.st_ino, "/usr/bin/clang-17"]
    assert observer.compiler_file(ident, 577813) is True
    assert observer.compiler_file(ident) is False


