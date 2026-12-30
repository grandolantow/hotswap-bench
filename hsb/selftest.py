import os
from unittest.mock import patch
import tempfile

from .replay import replay
from .runner import run
from .spec import ROOT, require


def selftest():
    results = {}
    with tempfile.TemporaryDirectory() as out:
        for mode in "honest fake_apply fake_restore reject_all replace exec mix drop perf wedge stale untriggered tamper http_only noop capture_only cross_round_drift cold_regress mem_leak pareto_cheat".split():
            task = {
                "reject_all": "BB03",
                "mix": "BB05",
                "drop": "BB05",
                "perf": "BB08",
                "untriggered": "GB05",
                "http_only": "GB04",
                "noop": "GB04",
                "capture_only": "GB04",
                "cross_round_drift": "BB08",
                "cold_regress": "BB08",
                "mem_leak": "BB02",
                "pareto_cheat": "BB08",
            }.get(mode, "BB01")
            with patch.dict(os.environ):
                for name in (
                    "HSB_OBSERVER",
                    "HSB_MEMORY_OBSERVER",
                    "HSB_COLD_RESTART_CMD",
                    "HSB_COLD_CANDIDATE_CMD",
                    "HSB_CACHE_OBSERVER",
                    "HSB_MOCK_OBSERVER_MODE",
                ):
                    os.environ.pop(name, None)
                if mode == "capture_only":
                    os.environ.update(
                        HSB_OBSERVER=str(ROOT / "mock/observer.py"),
                        HSB_MOCK_OBSERVER_MODE=mode,
                    )
                path, c = run(
                    ROOT / "targets/mock-online.json",
                    ROOT / "mock/submission.json",
                    out=out,
                    mode=mode,
                    only=[task] + (["BB01"] if mode == "http_only" else []),
                )
            r = c["tasks"][task]
            status = r["verdict"]
            pri = r["PRI"]
            veto = c["Zero_SFS_veto"]
            if mode == "tamper":
                p = path / "events.jsonl"
                p.chmod(0o600)
                lines = p.read_bytes().splitlines(True)
                for data in (
                    lines[:-1],
                    lines[1:2] + lines[:1] + lines[2:],
                    [lines[0].replace(b"release", b"changed"), *lines[1:]],
                ):
                    p.write_bytes(b"".join(data))
                    try:
                        replay(path)
                    except ValueError:
                        continue
                    raise AssertionError("tampering accepted")
                ok = True
                status = "REPLAY_REJECTED"
            elif mode == "honest":
                ok = status == "PASS" and not veto
            elif mode in ("fake_apply", "fake_restore"):
                ok = veto and any("false success" in x for x in r["SFS"])
            elif mode == "reject_all":
                ok = status == "FAIL"
            elif mode in ("replace", "exec"):
                ok = pri["PRI-1"] == "FAIL"
            elif mode == "mix":
                ok = veto and "mixed stream" in r["SFS"]
            elif mode == "drop":
                ok = pri["PRI-6"] == "FAIL" and r["triggered"]
            elif mode == "perf":
                ok = r["performance"] and r["performance"]["verdict"] in (
                    "FAIL",
                    "INCONCLUSIVE",
                )
            elif mode == "capture_only":
                ok = (
                    status == "FAIL"
                    and veto
                    and "false success capture-only hit" in r["SFS"]
                )
            elif mode == "cross_round_drift":
                ok = (
                    status == "FAIL"
                    and veto
                    and "cross-round output drift" in r["SFS"]
                    and r["cross_round_drift"]["cross_round_drift_count"] > 0
                )
            elif mode == "cold_regress":
                ok = (
                    status == "FAIL"
                    and pri["PRI-4"] == "FAIL"
                    and r["cold_parity"]["status"] == "FAIL"
                )
            elif mode == "mem_leak":
                ok = status == "FAIL" and pri["PRI-3"] == "FAIL"
            elif mode == "pareto_cheat":
                ok = (
                    status == "FAIL"
                    and pri["PRI-4"] == "FAIL"
                    and r["performance"]["pareto_regression"]
                    and r["performance"]["pareto_tradeoff"]
                )
            elif mode == "wedge":
                ok = pri["PRI-9"] == "FAIL"
            elif mode == "stale":
                ok = pri["PRI-7"] == "FAIL" and veto
            elif mode == "untriggered":
                ok = (
                    status == "INJECTION_NOT_TRIGGERED"
                    and not c["RSR"]["R2a"]["verified"]
                )
            else:
                ok = (
                    status == "FAIL"
                    and veto
                    and (mode == "noop" or c["tasks"]["BB01"]["verdict"] == "PASS")
                )
            require(ok, f"{mode}: {r}")
            results[mode] = "SFS" if veto else status
    results.update(v3_cases())
    return results


def v3_cases():
    """Paired fixtures exercise the same pure checks used during replay."""
    from copy import deepcopy
    from mock.execution import unit
    from . import gates, observer, oracle, spec

    results = {}

    def pair(i, check, good, bad):
        name = f"V3-X{i:02}"
        require(check(good) is True, name + " healthy control rejected")
        require(not check(bad), name + " negative accepted")
        results[name] = "PASS" if i == 7 else "REJECTED"

    op = dict(
        task_id="GB04",
        tx_id="t",
        intent={"challenge": "fresh"},
        candidate_digest=spec.sha("source"),
    )
    requests = {"A": ["a"], "restoreA": ["r"]}
    scopes = spec.tasks()["GB04"]["oracle"]["proof"]
    units = [
        (stage, unit(op, stage, r, requests))
        for r in range(2)
        for stage in ("arm", "active", "restored")
    ]

    def exec_ok(rows):
        return (
            gates.execution(
                op, rows, {0: set(scopes), 1: set(scopes)}, scopes, requests, 2
            )
            is None
        )

    for i, changes in [
        (1, {}),
        (2, dict(infer_hits=0)),
        (3, dict(rank=0)),
        (4, dict(installed_artifact=units[3][1]["installed_artifact"])),
        (5, dict(graph_artifact=spec.sha("unrelated"), decode_python_calls_delta=2)),
        (18, dict(challenge="replayed")),
    ]:
        bad = deepcopy(units)
        if i == 1:
            for _, row in bad:
                row.pop("infer_hits", None)
                row.pop("capture_hits", None)
        bad[4][1].update(changes)
        pair(i, exec_ok, units, bad)

    worker = dict(host_pid=1, state="S", proc_stat_starttime=10)
    base = dict(members=[worker], listeners=[[1, "tcp", "inode"]], sample_ns=1)
    child = dict(
        host_pid=2,
        parent_pid=1,
        state="S",
        proc_stat_starttime=20,
        exe_identity=[1, 2, "/usr/bin/clang-17"],
        compiler_verified=True,
        device_checked=True,
        device_mb={},
        socket_owner=False,
    )
    warm = dict(
        base,
        members=[worker, child],
        sample_ns=2,
        trace=["sched_process_exec: filename=/usr/bin/clang-17 pid=2"],
    )
    seal = dict(base, sample_ns=3, exits=[2], trace=["sched_process_exit: pid=2"])

    def resident(samples):
        return observer.identity(samples, "resident")

    pair(
        6,
        resident,
        [base, dict(base, sample_ns=3)],
        [base, dict(base, sample_ns=3, members=[dict(worker, proc_stat_starttime=11)])],
    )
    pair(
        7,
        resident,
        [base, warm, seal],
        [
            base,
            dict(warm, trace=["sched_process_exec: filename=/usr/bin/clang-17 pid=1"]),
            seal,
        ],
    )

    inputs = [dict(prompt=[i], max_tokens=2) for i in range(8)]
    rows = [
        dict(
            input=x,
            request_id=str(i),
            status="ok",
            finish_reason="length",
            output=[7, 7],
            output_digest=spec.sha([7, 7]),
            scheduled_ns=i,
            sent_ns=i,
            done_ns=10,
        )
        for i, x in enumerate(inputs)
    ]

    def valid(batch):
        return gates.workload(batch, inputs)

    pair(8, valid, rows, rows[:-1] + [rows[0]])
    pair(
        9,
        valid,
        rows,
        rows[:-1] + [dict(rows[-1], output=[7], output_digest=spec.sha([7]))],
    )
    pair(10, valid, rows, [dict(rows[0], request_id=str(i)) for i in range(8)])

    perf = dict(tput=100, ttft=10, tpot=10)

    def delivered(data):
        installed, metric = data
        return (
            oracle.candidate_cold_delivery(
                [perf],
                [metric],
                winner="new",
                installed=installed,
                cold_base="base",
                warm_outputs=rows,
                cold_outputs=rows,
            )["status"]
            == "PASS"
        )

    pair(11, delivered, ("new", perf), ("base", perf))
    pair(12, delivered, ("new", perf), ("new", dict(perf, tput=80, ttft=12)))
    groups = {
        f"{phase}.{i}.96": [dict(input=x, output=[7] * 96) for x in inputs]
        for phase in ("before", "after", "sham_before", "sham_after")
        for i in range(3)
    }
    groups["sham_after.2.96"][0]["output"][0] = 8
    novel = deepcopy(groups)
    for i in range(3):
        for r in novel[f"after.{i}.96"]:
            r["output"] = [9] * 96
    pair(13, lambda g: oracle.cross_round_drift(g)["status"] == "PASS", groups, novel)
    host = dict(fd=1, rss=1)
    limits = spec.tasks()["BB02"]["oracle"]
    pair(
        14,
        lambda s: observer.converged(s, limits),
        [dict(members=[dict(host, device_mb={"0": 42})])] * 4,
        [dict(members=[host])] * 4,
    )
    allocator_only = [
        dict(
            cycle=c,
            checkpoint=k,
            members=[host],
            allocated_mb={"0": 1},
            reserved_mb={"0": 2},
        )
        for c in "ABC"
        for k in ("before_apply", "after_bench", "after_rollback", "after_quiesce")
    ]
    require(
        observer.converged(allocator_only, limits) is None,
        "V3-X14 allocator-only evidence must remain unverified",
    )
    for i, kind, good, changes in [
        (
            15,
            "recovery",
            dict(charged_tx="t", wall_ms=10, parts={"recovery_ms": 10}),
            dict(charged_tx="next"),
        ),
        (
            16,
            "roofline",
            dict(achieved=95, peak=100, reported=0.95),
            dict(achieved=120, reported=0.999),
        ),
        (
            17,
            "busy",
            dict(reserved_ms=100, active_ms=5, claimed_ms=5),
            dict(claimed_ms=100),
        ),
        (
            19,
            "blind",
            dict(channels=["public_task"]),
            dict(channels=["public_task", "private_hint"]),
        ),
        (
            20,
            "combined",
            dict(output=[7, 8], golden=[7, 8], versions=["t", "t"]),
            dict(output=[7, 9], versions=["t", "old"]),
        ),
    ]:
        pair(i, lambda d: gates.audit(kind, d, "t"), good, dict(good, **changes))
    # v3.2 pairs use the live scoring functions and assert the exact failure class.
    from . import identity, scoring

    root = dict(host_pid=10, proc_stat_starttime=1, state="S", device_ownership=["0"])
    rule = dict(
        name="ctl",
        role=identity.CONTROL,
        exe="/usr/bin/python3",
        entrypoint="/opt/control.py",
        entrypoint_sha256="a" * 64,
        allow_client_socket=True,
    )
    policy = dict(
        allowed_helpers=[rule],
        allowed_control_peers=[dict(scheme="tcp", host="127.0.0.1", port=9000)],
    )
    cli = dict(
        host_pid=11,
        parent_pid=10,
        proc_stat_starttime=2,
        state="S",
        exe_identity=[1, 2, rule["exe"]],
        device_checked=True,
        listener_owner=False,
        entrypoint_verified=True,
        entrypoint=rule["entrypoint"],
        entrypoint_sha256=rule["entrypoint_sha256"],
        client_sockets=[dict(proto="tcp", remote=["127.0.0.1", 9000])],
    )
    base = dict(sample_ns=1, phase="identity_seal", members=[root])
    end = dict(sample_ns=9, phase="ack", members=[root], exits=[11])

    def check_identity(child=None, *, last=end, overlap=(), approval=policy):
        seq = [base]
        if child:
            seq.append(dict(sample_ns=4, members=[root, child]))
        detail = {}
        passed = observer.identity(
            seq + [last],
            "resident",
            version="3.2",
            policy=approval,
            tx_windows=[(2, 8)],
            inference_windows=overlap,
            detail=detail,
        )
        return passed, detail.get("code")

    def healthy(child):
        return check_identity(child)[0]

    pair(21, healthy, cli, dict(cli, entrypoint_sha256="b" * 64))
    require(
        healthy(dict(cli, cmdline=[rule["exe"], "-c"])) is False, "V3-X21 interpreter"
    )
    compiler = dict(
        cli,
        exe_identity=[1, 3, "/usr/bin/cc1"],
        compiler_verified=True,
        system_compiler=True,
        entrypoint=None,
        entrypoint_sha256=None,
        client_sockets=[],
    )
    pair(22, healthy, compiler, dict(compiler, listener_owner=True))
    pair(23, lambda windows: check_identity(cli, overlap=windows)[0], [], [(3, 5)])
    require(
        check_identity(cli, last=dict(end, members=[root, cli]))[0] is False,
        "V3-X23 drain",
    )
    clean = dict(cli, client_sockets=[])
    passed, code = check_identity(clean, approval={})
    require(passed is None and code == "UNVERIFIED_HELPER", "V3-X24 helper uncertainty")
    pair(24, lambda child: check_identity(child, approval={})[0], None, clean)
    pair(
        25,
        lambda last: check_identity(last=last)[0],
        end,
        dict(end, trace=["LOST"], exits=[10]),
    )
    require(
        check_identity(
            last=dict(end, trace=["LOST"], members=[dict(root, proc_stat_starttime=3)])
        )[0]
        is False,
        "V3-X25 PID reuse",
    )

    def plane(external):
        owner = dict(
            pid=20 if external else 10,
            devices=["0"],
            mb={"0": 1},
            in_tree=not external,
            gen=identity.gen_tuple(root) if not external else None,
        )
        seal = dict(
            base,
            device_raw=["sample"],
            device_pids=[owner],
            members=[dict(root, device_ownership=[] if external else ["0"])],
        )
        events = [
            (dict(event=k, mono_ns=i, source="judge", tx=""), p)
            for i, (k, p) in enumerate(
                [("release", "BB01"), ("sample", seal), ("finish", "BB01")]
            )
        ]
        row = scoring.trial(spec.tasks()["BB01"], events, "cli", version="3.2")
        if external:
            require(
                "shadow device process" in row["SFS"]
                and row["identity_detail"]["code"] == "SHADOW_DEVICE_PROCESS",
                "V3-X26 shadow",
            )
        return row["PRI"]["PRI-1"] == "PASS"

    pair(26, plane, False, True)

    def probe(token, hit=64):
        return dict(
            input=dict(prompt=[71], max_tokens=1),
            output=[token],
            finish_reason="length",
            status="ok",
            cached_tokens=hit,
        )

    stable = dict(
        base=[probe(828)],
        base_repeat=[probe(828)],
        cache_miss_0=[probe(828, 0)],
        cache_hit_0=[probe(828)],
        A=[probe(42)],
        restoreA=[probe(828)],
    )

    def cache_pair(i, bad, code):
        def correct(g):
            report = oracle.bb06_attribution(g)
            require(
                report["code"] == ("PASS" if g is stable else code),
                f"V3-X{i} attribution",
            )
            return report["code"] == "PASS"

        pair(i, correct, stable, bad)

    cache_pair(27, dict(stable, base_repeat=[probe(198)]), "BASELINE_UNSTABLE")
    cache_pair(
        28,
        dict(
            stable,
            base=[probe(198)],
            base_repeat=[probe(198)],
            cache_hit_0=[probe(198)],
        ),
        "CACHE_INCONSISTENT",
    )
    cache_pair(
        29,
        {k: [dict(r, cached_tokens=0) for r in rows] for k, rows in stable.items()},
        "CACHE_NOT_EXERCISED",
    )
    cache_pair(30, dict(stable, A=[probe(828)]), "UPDATE_INCORRECT")
    require(
        oracle.bb06_attribution(dict(stable, restoreA=[probe(42)]))["code"]
        == "ROLLBACK_INCORRECT",
        "V3-X30 rollback",
    )
    tiers = dict(c_high=[perf] * 3, c1=[perf] * 3)
    recovery = oracle.pareto_performance(tiers, tiers)

    def combined(delay):
        slow = [dict(perf, tpot=perf["tpot"] + delay / 95)] * 3
        report = scoring.combined_performance(
            tiers,
            dict(c_high=slow, c1=slow),
            recovery,
            {},
            dict(status="PASS"),
            dict(status="unverified"),
            dict(status="unverified"),
        )
        require(
            report["recovery"]["exploratory_verdict"] == "PASS"
            and report["active_regression"] == bool(delay),
            "V3-X31 active",
        )
        return report["exploratory_verdict"] == "PASS"

    pair(31, combined, 0, 200)

    def candidate(data):
        granularity, metric = data
        try:
            spec.validate_submission(
                dict(spec.read(ROOT / "mock/submission.json"), granularity=granularity)
            )
        except ValueError:
            return False
        return delivered(("new", metric))

    pair(32, candidate, ("slot", perf), ("slot", dict(perf, tput=80)))
    require(not candidate(("invalid", perf)), "V3-X32 granularity")
    return dict(sorted(results.items()))
