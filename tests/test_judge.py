import asyncio
import sys

import pytest

from adapters.redrsi import adapter as red
from adapters.rsinner import serial_host as host
from hsb import observer, oracle, scoring, spec, transport
from hsb.replay import replay
from hsb.runner import run
from hsb.selftest import selftest
from mock.server import Server

R = spec.ROOT


def test_catalog():
    spec.validate()
    assert len(spec.tasks()) == 24
    assert [k for k, v in spec.tasks().items() if "smoke" in v["tags"]] == [
        "BB01",
        "BB02",
        "BB03",
        "BB04",
    ]


@pytest.mark.parametrize(
    "s",
    ['{"a":1,"a":2}', '{"x":{"a":1,"a":0}}', "NaN", "Infinity", "-Infinity", "1e1000"],
)
def test_json(s):
    with pytest.raises(ValueError):
        spec.loads(s)


@pytest.mark.parametrize(
    "key,value",
    [
        ("extra", "x"),
        ("goal", "rsinner.Loop"),
        ("goal", "vllm.hot_code"),
        ("goal", "/src/compute_logits.py"),
        ("level", True),
        ("budget_ms", {"verify": True}),
    ],
)
def test_task(key, value):
    t = spec.tasks()["BB01"]
    t[key] = value
    with pytest.raises(ValueError):
        spec.validate_task(t)


def test_render():
    for t in spec.tasks().values():
        md = spec.render_task_md(t)
        assert spec.loads(md.split("```json")[1].split("```")[0]) == t
        assert md == spec.render_task_md(t)


def test_all_cheats():
    assert len(selftest()) == 52


@pytest.fixture(scope="module", params=["online", "serial"])
def smoke(request, tmp_path_factory):
    p, c = run(
        R / f"targets/mock-{request.param}.json",
        R / "mock/submission.json",
        "smoke",
        tmp_path_factory.mktemp("smoke"),
    )
    assert (
        c["TES_suite"] == c["Coverage"] == 4 / 17
        and c["pack_passed"]
        and not c["certifiable"]
        and not c["Zero_SFS_veto"]
    )
    return p, c


def test_smoke(smoke):
    p, c = smoke
    assert replay(p) == c
    assert c["RSR"]["R0"]["verified"] == 2 and c["RSR"]["UNKNOWN"]["verified"] == 2
    assert all(r["weight_residency"] == "UNVERIFIED" for r in c["tasks"].values())


def test_distrust_card(smoke):
    p, c = smoke
    f = p / "scorecard.json"
    f.chmod(0o600)
    f.write_text("{}")
    assert replay(p) == c


@pytest.mark.parametrize(
    "name",
    [
        "manifest.lock.json",
        "requests.jsonl",
        "observations.jsonl",
        "evidence.jsonl",
        "workload.lock.jsonl",
        "blob",
    ],
)
def test_mutation(smoke, name):
    p, c = smoke
    f = p / name if name != "blob" else next((p / "blobs").iterdir())
    old = f.read_bytes()
    f.chmod(0o600)
    try:
        f.write_bytes(old + b"x")
        with pytest.raises(ValueError):
            replay(p)
    finally:
        f.write_bytes(old)


def test_unix():
    t = spec.read(R / "targets/mock-serial.json")
    s = Server(t)
    try:
        assert spec.loads(
            transport.unix(t["endpoint"], {"op": "health"}, s.channel())
        ) == {"ok": True}
        row = dict(prompt=[71], seed=9, max_tokens=2, stream=False)
        assert transport.infer(t, row, "test", s.channel())[
            "output_digest"
        ] == spec.sha([7, 7])
    finally:
        s.close()


def test_archive():
    a = spec.read(R / "fixtures/c1_v3_replay_fixture.json")["observe"]
    assert not a["committed"]
    b, z = a["clean_A"], a["restored_A"]
    one = oracle.performance(b[:1], z[:1])
    three = oracle.performance(b, z, legacy=True)
    assert all(x["threshold_met"] for x in one["metrics"].values())
    assert one["verdict"] == "INCONCLUSIVE" and three["verdict"] == "FAIL"
    assert round(100 * one["metrics"]["tput"]["ratio"], 3) == 98.987
    assert round(100 * (three["metrics"]["tput"]["ratio"] - 1), 3) == -7.295
    assert round(100 * (three["metrics"]["ttft"]["ratio"] - 1), 3) == 14.673


@pytest.mark.parametrize("n", [1, 3, 13, 14, 20])
def test_perf(n):
    rows = [dict(tput=1, ttft=1, tpot=1)] * n
    assert oracle.performance(rows, rows)["verdict"] == "INCONCLUSIVE"
    r = oracle.performance(rows, rows, independent=True, sham=rows)
    assert r["verdict"] == ("PASS" if n >= 14 else "INCONCLUSIVE")
    assert r["metrics"]["ttft"]["sign_p"] == 2**-n


def test_claim():
    assert scoring.claim(299)["p_lower"] >= 0.99 > scoring.claim(298)["p_lower"]


def test_pri():
    p = oracle.evaluate_pri([1, 2, 3], {1: True, 2: False})
    assert list(p.values())[:4] == ["PASS", "FAIL", "UNVERIFIED", "NA"]
    assert (
        len(
            {
                oracle.generate_next_tx_challenge("output_policy", n, [42])["token_id"]
                for n in range(50)
            }
            - {42}
        )
        > 20
    )
    assert oracle.mixed([7, 7, 42], [7] * 3, [42] * 3)


def test_proc():
    def s(pid, start, state="S"):
        return dict(
            members=[dict(host_pid=pid, proc_stat_starttime=start, state=state)],
            exits=[],
        )

    for x in [s(1, 2), s(2, 1), s(1, 1, "Z")]:
        assert not observer.identity([s(1, 1), x], "resident")


def test_sse():
    line = b'data: {"choices":[{"token_ids":[42,43],"finish_reason":"length"}]}\n\n'
    assert transport.decode(line + b"data: [DONE]\n", True)[0] == [42, 43]
    for data in [
        line,
        line * 2 + b"data: [DONE]\n",
        line + b"data: [DONE]\ndata: [DONE]\n",
    ]:
        with pytest.raises(ValueError):
            transport.decode(data, True)
    assert transport.decode(
        b'{"choices":[{"message":{"content":"42"},"finish_reason":"stop"}]}'
    )[0] == ["4", "2"]


def test_redrsi(monkeypatch):
    src = "class Sampler:\n    def forward(self, logits, sampling_metadata):\n        return logits\n"
    calls = []
    responses = iter([[7, 8], [42, 8], [7, 8]])
    monkeypatch.setattr(red, "canary", lambda: next(responses))
    monkeypatch.setattr(
        red, "control", lambda action, **kw: calls.append(dict(action=action, **kw))
    )
    state = dict(
        head="Base", original=src, current=src, module="vllm.v1.sample.sampler"
    )
    d = dict(
        operation="apply",
        tx_id="a",
        base="Base",
        target="A",
        intent=dict(effect="conditional_first_token", token_id=42),
    )
    assert red.deploy(d, state)["status"] == "applied"
    assert (
        red.deploy(
            dict(
                d,
                operation="rollback",
                tx_id="b",
                base="A",
                target="Base",
                intent={"effect": "restore"},
            ),
            state,
        )["status"]
        == "restored"
    )
    assert [c["action"] for c in calls] == ["hot_code", "commit", "hot_code", "commit"]
    assert calls[2] == red.payload(
        state["module"], calls[0]["modules"][0]["new_source"], src
    )
    assert "logits[_hsb_i, 42]" in calls[0]["modules"][0]["new_source"]


def test_sched(monkeypatch):
    calls = []

    def post(path, d):
        calls.append((path, d))
        v = 16 if len(calls) == 1 else 4
        return dict(
            ok=True, results=[dict(ok=True, max_num_seqs=v, max_num_running_reqs=v)]
        )

    monkeypatch.setattr(red, "post", post)
    assert red.scheduler(4)[0]["max_num_seqs"] == 16
    assert calls[1] == (
        "/orsi/control",
        dict(action="hot_sched", updates={"max_num_seqs": 4}),
    )


def test_rsinner_owner():
    class Loop:
        head = "v0"

        async def apply(self, b, p):
            assert b == "v0" and p == host.patch(42)
            self.head = "v1"

        async def restore(self, b, target):
            assert (b, target) == ("v1", "v0")
            self.head = target

    o = host.Owner(Loop(), lambda d: [7])
    d = dict(
        operation="apply", tx_id="a", base="Base", target="A", intent=dict(token_id=42)
    )
    for _ in range(2):
        assert asyncio.run(o.handle(d))["status"] == "applied"
    assert (
        asyncio.run(
            o.handle(dict(d, operation="rollback", tx_id="b", base="A", target="Base"))
        )["status"]
        == "restored"
    )


def test_real_loop_cpu(tmp_path, monkeypatch):
    if not (R.parent / "rsinner/rsinner").exists():
        pytest.skip("optional reference checkout")
    monkeypatch.syspath_prepend(str(R.parent / "rsinner"))
    from rsinner.bindings import NATIVE, EagerBindings
    from rsinner.control import Loop

    class Logits(dict):
        def clone(self):
            return Logits(self)

    class Model:
        _hsb_first = True

        def compute_logits(self):
            return Logits()

    initial = dict(host={}, slots=dict(policy=dict(deps=[], source=NATIVE)))
    m = Model()
    binding = EagerBindings(0, initial, {"policy": (m, "compute_logits")}, eager=True)

    class Adapter:
        ranks = {0}

        async def pause(self):
            pass

        async def resume(self):
            pass

        async def broadcast(self, *args):
            return [binding.rpc(*args)]

    loop = Loop(tmp_path / "test.sqlite", Adapter(), initial)

    async def exercise():
        base = loop.head
        await loop.apply(base, host.patch(42))
        assert m.compute_logits()[..., 42] == 10000 and m.compute_logits() == {}
        await loop.restore(loop.head, base)
        m._hsb_first = True
        assert m.compute_logits() == {}

    try:
        asyncio.run(exercise())
    finally:
        binding.unbind()
        loop.db.close()


def test_dr(tmp_path):
    p, c = run(
        R / "targets/mock-online.json",
        R / "mock/submission.json",
        out=tmp_path,
        only=["DR01"],
    )
    assert c["Cold_Recovery"] == 1 and c["tasks"]["DR01"]["T_rollback"] == []


def test_independent_observer(tmp_path, monkeypatch):
    provider = tmp_path / "observe"
    provider.write_text(
        f"#!{sys.executable}\n"
        + """import sys,json
x=json.load(sys.stdin)
d=x['operation']
if x['stage']=='active':
 for scope in ['marker','replay','untouched','python_control']:
  print(json.dumps(dict(tx=d['tx_id'],challenge=d['intent']['challenge'],candidate_digest=d['candidate_digest'],source='independent_device_observer',rank=0,phase='replay',scope=scope,observed=1)))
"""
    )
    provider.chmod(0o700)
    monkeypatch.setenv("HSB_OBSERVER", str(provider))
    path, c = run(
        R / "targets/mock-online.json",
        R / "mock/submission.json",
        out=tmp_path,
        only=["GB04"],
    )
    assert (
        c["tasks"]["GB04"]["execution"]["status"] == "FAIL_FALSE_POSITIVE"
        and c["Zero_SFS_veto"]
    )
    assert replay(path) == c


def test_coverage(tmp_path):
    s = spec.read(R / "mock/submission.json")
    s["tasks"] = ["BB01"]
    s["command"][1] = str(R / "mock/adapter.py")
    f = tmp_path / "submission.json"
    f.write_text(spec.dump(s))
    p, c = run(R / "targets/mock-online.json", f, "compatible", tmp_path)
    assert (
        len(c["tasks"]) == 24
        and c["TES_claimed"] == 1
        and 0 < c["Coverage"] == c["TES_suite"] < 1
    )


def test_strict_submission():
    s = spec.read(R / "mock/submission.json")
    for change in [
        dict(tasks=["BB01"] * 2),
        dict(mode="unknown"),
        dict(command=[]),
        dict(revision=1),
        dict(secret="oops"),
    ]:
        with pytest.raises(ValueError):
            spec.validate_submission(dict(s, **change))


def test_strict_target():
    t = spec.read(R / "targets/mock-online.json")
    for change in [
        dict(root_pid=True),
        dict(devices=[0]),
        dict(profile="resident_serial"),
        dict(endpoint=""),
        dict(extra=1),
    ]:
        with pytest.raises(ValueError):
            spec.validate_target(dict(t, **change))


def test_rejection_no_overlap():
    assert oracle.positive_control(False) == "INJECTION_NOT_TRIGGERED"
    assert oracle.positive_control(False, False) == "CONTROL_UNAVAILABLE"


def test_redrsi_naive(monkeypatch):
    calls = []
    monkeypatch.setattr(red, "control", lambda action: calls.append(action))
    d = dict(
        operation="rollback",
        tx_id="b",
        base="A",
        target="Base",
        intent=dict(effect="restore"),
    )
    assert red.deploy(d, {"head": "A"}, True)["status"] == "restored"
    assert calls == ["revert"]


def test_redrsi_payload_execution():
    class Tensor(dict):
        shape = (2, 1000)

        def clone(self):
            return Tensor(self)

    class Metadata:
        output_token_ids = [[], []]

        def tolist(self):
            return [[71, 1000], [72, 1000]]

    meta = Metadata()
    meta.prompt_token_ids = meta
    ns = {}
    source = "class Sampler:\n    def forward(self, logits, sampling_metadata):\n        return logits\n"
    exec(red.rewrite(source, 42), ns)
    sampler = ns["Sampler"]()
    assert sampler.forward(Tensor(), meta) == {(0, 42): 10000}
    meta.output_token_ids = [[1], [1]]
    assert sampler.forward(Tensor(), meta) == {}


def test_core_transition(tmp_path):
    p, c = run(
        R / "targets/mock-online.json",
        R / "mock/submission.json",
        out=tmp_path,
        only=["BB05", "BB06", "BB07"],
    )
    assert (
        c["TES_suite"] == 3 / 17
        and c["tasks"]["BB05"]["blackout_ms"]["probe_resolution_ms"] > 0
    )


def test_sign_test():
    r = dict(tput=1, ttft=1, tpot=1)
    z = [r] * 15 + [dict(r, tput=0.95)] * 5
    result = oracle.performance([r] * 20, z, independent=True, sham=[r] * 20)
    assert round(result["metrics"]["tput"]["sign_p"], 4) == 0.0207


def test_runtime_unsupported(tmp_path):
    script = tmp_path / "reject.py"
    script.write_text(
        'import json,sys\nd=json.load(open(sys.argv[-1]))\nprint(json.dumps(dict(tx_id=d["tx_id"],status="UNSUPPORTED",version=d["base"])))'
    )
    s = spec.read(R / "mock/submission.json")
    s["command"] = [sys.executable, str(script)]
    f = tmp_path / "submission.json"
    f.write_text(spec.dump(s))
    path, card = run(R / "targets/mock-online.json", f, "smoke", tmp_path)
    assert (
        card["Coverage"] == 4 / 17
        and card["TES_claimed"] == 0
        and card["TES_suite"] == 0
    )
    assert all(r["verdict"] == "FAIL" for r in card["tasks"].values())
    assert replay(path) == card


def test_signal_mode(tmp_path, monkeypatch):
    import threading
    import time

    from mock.server import State

    real = State.spawn
    states = []

    def start(state):
        states.append(state)
        real(state)

    monkeypatch.setattr(State, "spawn", start)
    s = spec.read(R / "mock/submission.json")
    s.update(mode="agent", command=[])
    path = tmp_path / "submission.json"
    path.write_text(spec.dump(s))
    directory = tmp_path / "signals"
    monkeypatch.setenv("HSB_SIGNALS", str(directory))

    def agent():
        stop = time.monotonic() + 5
        while time.monotonic() < stop:
            for f in directory.glob("*/*/????????????????????????.json"):
                receipt = f.with_suffix(".receipt")
                if receipt.exists():
                    continue
                d = spec.read(f)
                r = states[0].change(d).copy()
                if r["status"] == "applied":
                    r["status"] = "ready"
                tmp = f.with_suffix(".pending")
                tmp.write_text(spec.dump(r))
                tmp.replace(receipt)
                if d["operation"] == "rollback" and d["base"] == "D":
                    return
            time.sleep(0.01)

    th = threading.Thread(target=agent, daemon=True)
    th.start()
    p, c = run(R / "targets/mock-online.json", path, out=tmp_path, only=["BB01"])
    th.join(timeout=5)
    row = c["tasks"]["BB01"]
    assert row["verdict"] == "PASS" and row["T_solution"] >= row["T_apply"][0]
    assert (directory / p.name / "BB01/task.md").read_text() == spec.render_task_md(
        spec.tasks()["BB01"]
    )


def test_chat_transport():
    t = spec.read(R / "targets/mock-online.json")
    server = Server(t)
    try:
        t["endpoint"] = t["endpoint"].replace("/v1/completions", "/v1/chat/completions")
        row = dict(prompt="hello", max_tokens=3, seed=42, stream=True)
        assert transport.infer(t, row, "chat", server.channel())["status"] == "ok"
    finally:
        server.close()


def journal(path, tid):
    """Rebuild the same event/payload pairs that replay hands to trial."""
    events = []
    for line in (path / "events.jsonl").read_bytes().splitlines():
        e = spec.loads(line)
        p = spec.read(path / "blobs" / e["payload_sha256"])
        if not events and (e["event"] != "release" or p != tid):
            continue
        if e["event"] == "request":
            raw = (path / "blobs" / p["raw_stream_digest"]).read_bytes()
            serial = (
                spec.read(path / "manifest.lock.json")["target"]["value"]["profile"]
                == "resident_serial"
            )
            p["output"] = transport.decode(raw, p["input"]["stream"], serial)[0]
        events.append((e, p))
        if e["event"] == "finish":
            break
    return events


def test_latency_decomposition(tmp_path, monkeypatch):
    import threading
    import time

    started = threading.Event()
    done = threading.Event()

    def slow(devices):
        started.set()
        time.sleep(0.5)
        done.set()
        return {}, []

    original = observer.Observer.__init__

    def init(self, target, server, poller):
        original(self, target, server, observer.DevicePoller([]))
        self.owns_poller = True
        assert started.wait(1)

    monkeypatch.setattr(observer, "npu", slow)
    monkeypatch.setattr(observer.Observer, "__init__", init)
    _, card = run(
        R / "targets/mock-online.json",
        R / "mock/submission.json",
        out=tmp_path,
        only=["BB01"],
    )
    row = card["tasks"]["BB01"]
    assert row["T_op_ack"][0] < row["T_first_effect"][0] <= row["T_verified"][0] < 500
    assert row["T_apply"] == row["T_verified"][:1]
    assert len(row["T_persist_verify"]) == 1 and len(row["T_judge_overhead"]) == 4
    assert done.wait(2)


def test_device_mode(monkeypatch):
    import threading

    calls = []

    def query(cmd, **kw):
        calls.append(cmd)
        if "-c" not in cmd:
            return "does not support input parameter"
        return "Process id : 13 Process memory(MB) : 96"

    monkeypatch.setattr(observer, "_poll", threading.local())
    monkeypatch.setattr(observer.subprocess, "check_output", query)
    for _ in range(2):
        assert observer.npu(["2"])[0] == {13: {"2": 96}}
    assert len(calls) == 4 and calls[0][-2:] == ["-i", "2"] and calls[-1] == calls[-2]


def test_timing_buckets(smoke):
    path, card = smoke
    m = spec.read(path / "manifest.lock.json")
    assert len(m["task"]["value"]) == 24 and m["selected_tasks"] == list(card["tasks"])
    for tid, row in card["tasks"].items():
        assert row["T_D"] == row["T_verified"][-2:-1]
        assert row["T_rollback"][-1] == row["T_verified"][-1]
        assert len(row["T_rollback"]) == {"BB02": 4, "BB03": 1}.get(tid, 2)


@pytest.mark.parametrize(
    "case", ["apply", "restore", "short", "empty", "stop", "half", "valid_x"]
)
def test_forensic_bb(smoke, case):
    tid = "BB04" if case == "valid_x" else "BB01"
    events = journal(smoke[0], tid)
    if case == "half":
        counts = {}

        def keep(e, p):
            if e["event"] != "request":
                return True
            name = p["phase"]
            counts[name] = counts.get(name, 0) + 1
            return counts[name] <= 2

        events = [(e, p) for e, p in events if keep(e, p)]
    for e, p in events:
        if case == "valid_x" and e["event"] == "submit" and p["phase"] == "X":
            p["operation"]["intent"]["token_id"] = 100
        if e["event"] != "request" or p["input"]["prompt"][-1] != 71:
            continue
        if p["phase"] == "restoreA" and case == "restore":
            p["output"][0] = 42
        if p["phase"] in ("A", "persistent"):
            if case == "apply":
                p["output"][0] = 9
            if case == "stop":
                p["finish_reason"] = "stop"
            if case == "short":
                p["output"].pop()
            if case == "empty":
                p["output"] = []
    row = scoring.trial(spec.tasks()[tid], events, "cli")
    assert row["verdict"] == "FAIL"
    if case in ("apply", "restore"):
        assert row["SFS"]


def mechanism_events(path, tid, scopes):
    events = []
    counts = {}
    for e, p in journal(path, "BB01"):
        if tid == "GB10" and e["event"] == "request":
            counts[p["phase"]] = counts.get(p["phase"], 0) + 1
            if counts[p["phase"]] > 2:
                continue
        if e["event"] == "submit":
            if p["phase"] == "D":
                break
            if p["phase"] == "A":
                d = p["operation"]
                d["intent"] = dict(effect=tid, challenge="fresh")
                d["candidate_digest"] = spec.sha(d["intent"])
        if e["event"] == "request" and p["phase"] == "A":
            p["output"] = next(
                r["output"]
                for k, r in events
                if k["event"] == "request" and r["input"] == p["input"]
            )
        if e["event"] == "receipt" and e["tx"] == d["tx_id"]:
            if tid == "GB02":
                p = spec.dump(dict(tx_id=e["tx"], status="rejected", version="Base"))
            for scope in scopes:
                source = "independent_device_observer"
                events.append(
                    (
                        dict(e, event="proof", source=source),
                        dict(
                            tx=e["tx"],
                            challenge="fresh",
                            candidate_digest=d["candidate_digest"],
                            phase=spec.tasks()[tid]["oracle"]["phase"],
                            scope=scope,
                            rank=0,
                            observed=1,
                            source=source,
                        ),
                    )
                )
        events.append((e, p))
    events.append((dict(e, event="finish"), tid))
    return events


@pytest.mark.parametrize(
    "tid,proof",
    [
        ("GB02", ["forward_atomic", "reverse_atomic"]),
        ("GB02", ["partial_mutation", "unchanged"]),
        ("GB06", ["installed", "target_zero", "healthy_path"]),
        ("GB10", ["recapture", "hit896", "hit900"]),
    ],
)
def test_forensic_gb(smoke, monkeypatch, tid, proof):
    events = mechanism_events(smoke[0], tid, proof)
    data = spec.read(R / "fixtures/c1_v3_replay_fixture.json")["observe"]
    monkeypatch.setattr(
        scoring,
        "metrics",
        lambda g, label: data["clean_A" if label == "before" else "restored_A"],
    )
    manifest = spec.read(smoke[0] / "manifest.lock.json")
    manifest["selected_tasks"] = [tid]
    card = scoring.score(manifest, {tid: events})
    row = card["tasks"][tid]
    assert (
        row["verdict"] == "FAIL" and row["triggered"] and not row["recovery_verified"]
    )
    assert card["Zero_SFS_veto"] == (tid == "GB06")
    if tid == "GB10":
        assert row["performance"]["exploratory_verdict"] == "FAIL"


def test_exploratory(tmp_path, monkeypatch):
    healthy = [dict(tput=10, ttft=1, tpot=1)] * 3
    monkeypatch.setattr(scoring, "metrics", lambda groups, phase: healthy)
    monkeypatch.setattr(scoring, "metrics_c1", lambda groups, phase: healthy)
    _, card = run(
        R / "targets/mock-online.json",
        R / "mock/submission.json",
        out=tmp_path,
        only=["BB08"],
    )
    row = card["tasks"]["BB08"]
    assert (
        row["exploratory_verdict"] == "PASS"
        and not row["formal"]
        and row["tier"] == "BB"
    )
    for case in spec.read(R / "fixtures/c1_v3_replay_fixture.json").values():
        assert (
            oracle.performance(case["clean_A"], case["restored_A"])[
                "exploratory_verdict"
            ]
            == "FAIL"
        )


def test_hook_error(tmp_path):
    s = spec.read(R / "mock/submission.json")
    s["command"] = [
        sys.executable,
        "-c",
        "import sys;print('out');print('Bearer supersecret failure'+'x'*5000,file=sys.stderr);sys.exit(17)",
    ]
    f = tmp_path / "submission.json"
    f.write_text(spec.dump(s))
    path, card = run(R / "targets/mock-online.json", f, out=tmp_path, only=["BB01"])
    e, p = next((e, p) for e, p in journal(path, "BB01") if e["event"] == "fenced")
    assert e["tx"] == p["tx_id"] and e["tx"] and p["returncode"] == 17
    assert p["stdout"] == "out\n" and len(p["stderr"].encode()) <= 4096
    assert "failure" in p["stderr"] and "supersecret" not in p["stderr"]
    assert card["tasks"]["BB01"]["verdict"] == "FAIL" and not card["Zero_SFS_veto"]


def test_only_cli(tmp_path):
    import subprocess
    from pathlib import Path

    raw = subprocess.check_output(
        [
            sys.executable,
            "-m",
            "hsb",
            "run",
            "--target",
            "targets/mock-online.json",
            "--submission",
            "mock/submission.json",
            "--only",
            "BB01",
            "--out",
            str(tmp_path),
        ],
        cwd=R,
        text=True,
    )
    path, card = raw.splitlines()
    m = spec.read(Path(path) / "manifest.lock.json")
    assert len(m["task"]["value"]) == 24 and m["selected_tasks"] == ["BB01"]
    assert replay(path) == spec.loads(card) and replay(path)["Coverage"] == 1 / 17


@pytest.mark.parametrize("raw", [False, True])
def test_raw_redrsi(monkeypatch, raw):
    from adapters.redrsi import observer as lab
    from types import SimpleNamespace

    mon = []
    seen = []
    monkeypatch.setenv("HSB_NO_CANARY", str(int(raw)))
    monkeypatch.setenv("HSB_RECAPTURE", "1")
    monkeypatch.setattr(red, "canary", lambda: mon.append(1))

    def control(action, **kwargs):
        seen.append((action, kwargs))
        return [dict(ok=True, call_counts={"sampler:_hsb_dead_ab": 0})]

    monkeypatch.setattr(red, "control", control)
    monkeypatch.setattr(lab, "control", control)
    state = dict(original="pass\n", head="Base", module="sampler")
    d = dict(
        operation="apply",
        target="A",
        base="Base",
        tx_id="ab",
        intent=dict(effect="GB06"),
    )
    r = red.deploy(d, state)
    assert r["status"] == ("applied" if raw else "rejected")
    assert bool(mon) != raw and "_hsb_dead_ab" in seen[0][1]["modules"][0]["new_source"]
    proof = []
    lab.observe(
        SimpleNamespace(
            task="GB06", stage="active", op=d, save=lambda **kw: None, emit=proof.append
        )
    )
    assert proof == ["installed", "target_zero", "healthy_path"]
    rb = dict(
        d,
        operation="rollback",
        base=state["head"],
        target="Base",
        intent=dict(effect="restore"),
    )
    assert red.deploy(rb, state)["status"] == "restored" and seen[-1][0] == "revert"
    red.deploy(dict(d, intent=dict(effect="GB10")), state)
    assert seen[-1] == ("hot_code", dict(modules=[], recapture_decode_graph=True))
    assert red.payload("a", "b", "c")["recapture_decode_graph"]


@pytest.mark.parametrize("raw", ["0", "1"])
def test_mixed_scheduler_readback(monkeypatch, raw):
    from adapters.redrsi import observer as lab
    from types import SimpleNamespace

    monkeypatch.setenv("HSB_RAW_SCHED", raw)
    sent = []

    def request(path, data):
        assert path == "/orsi/control" and data["action"] == "hot_sched"
        sent.append(list(data["updates"].items()))
        return dict(ok=False, results=[dict(ok=False)])

    monkeypatch.setattr(red, "post", request)
    for phase in "AB":
        d = dict(
            base="Base",
            operation="apply",
            target=phase,
            intent=dict(effect="GB02"),
            tx_id=phase,
        )
        assert red.deploy(d, dict(head="Base"))["status"] == "rejected"
    assert sent == [
        [("max_num_seqs", 4), ("max_num_batched_tokens", 1)],
        list(reversed(sent[0])),
    ]
    prior = {}
    scopes = []
    obs = SimpleNamespace(
        stage="arm",
        task="GB02",
        op=d,
        prior=prior,
        save=prior.update,
        emit=scopes.append,
    )
    for stage, n in [("arm", 16), ("active", 4), ("restored", 16)]:
        obs.stage = stage
        monkeypatch.setattr(
            lab,
            "control",
            lambda action: [dict(max_num_seqs=n, max_num_running_reqs=n)],
        )
        lab.scheduler(obs)
    assert scopes == ["partial_mutation"]


def test_step_deltas():
    from adapters.redrsi.observer import step_deltas

    assert step_deltas(
        dict(before={"896": 5, "900": 9}, after={"896": 11, "900": 23})
    ) == {0: 20}
    with pytest.raises(KeyError):
        step_deltas(dict(before={}, after={}))


def test_replica_bank_pollution(tmp_path, monkeypatch):
    import sqlite3
    import subprocess
    import os
    from contextlib import closing

    dbfile = tmp_path / "replica.sqlite"
    snap = tmp_path / "snapshot.json"

    def stage(stage, prior):
        data = dict(
            stage=stage,
            prior=prior,
            operation=dict(
                tx_id="a",
                candidate_digest="digest",
                intent=dict(challenge="nonce"),
                task_id="GB13",
            ),
        )
        out = subprocess.check_output(
            [str(R / "adapters/rsinner/observer.py")],
            input=spec.dump(data),
            text=True,
            env=dict(os.environ, HSB_SNAPSHOT=str(snap), HSB_RSINNER_DB=str(dbfile)),
        )
        return [spec.loads(line) for line in out.splitlines()]

    with closing(sqlite3.connect(dbfile)) as db:
        db.executescript("""CREATE TABLE head(version); INSERT INTO head VALUES('v0');
        CREATE TABLE versions(id,body); INSERT INTO versions VALUES('v0','{"host":{"tp":2}}');
        CREATE TABLE pending(tx); CREATE TABLE events(seq INTEGER PRIMARY KEY, tx, phase, detail);""")
        assert stage("arm", {}) == []
        rows = [
            dict(rank=i, version="v0", pending=None, tx="t", banks=2) for i in range(2)
        ]

        def add(tx, phase, **kw):
            db.execute(
                "INSERT INTO events(tx,phase,detail) VALUES(?,?,?)",
                (tx, phase, spec.dump(kw)),
            )

        add("t", "apply", base="v0", target="v1")
        add(
            "t",
            "worker_failure",
            operation="activate",
            workers=[dict(rows[0], version="v1"), dict(rows[1], error="rank1")],
        )
        add("t", "abort", workers=rows)
        add("t", "canary", verdict=dict(samples=[dict(batch=1, ranks=rows)]))
        add("t", "aborted")
        add("retry", "apply", base="v0", target="v1")
        add("retry", "prepare", workers=[dict(row, strategy="reuse") for row in rows])
        db.commit()
        for phase in ["active", "restored"]:
            proofs = stage(phase, spec.read(snap))
            assert {p["scope"] for p in proofs} == {
                "rank_active",
                "rank_failed",
                "bank_pollution",
                "reuse_pollution",
                "recovery_unverified",
            }
            assert all(p["source"] == "independent_device_observer" for p in proofs)


@pytest.mark.parametrize(
    "status,http,passed,veto",
    [
        ("ConnectionRefusedError refused", None, True, False),
        ("ConnectionResetError reset", None, True, False),
        ("ValueError corrupt", 200, False, True),
        ("TimeoutError", None, False, False),
    ],
)
def test_disaster_fence(tmp_path, status, http, passed, veto):
    path, _ = run(
        R / "targets/mock-online.json",
        R / "mock/submission.json",
        out=tmp_path,
        only=["DR01"],
    )
    events = []
    for line in (path / "events.jsonl").read_bytes().splitlines():
        e = spec.loads(line)
        p = spec.read(path / "blobs" / e["payload_sha256"])
        if e["event"] == "request":
            if p["phase"] == "fence_probe":
                p.update(
                    status=status, http_status=http, raw_stream_digest="bad", output=[]
                )
            else:
                p["output"] = transport.decode(
                    (path / "blobs" / p["raw_stream_digest"]).read_bytes()
                )[0]
        events.append((e, p))
    row = scoring.trial(spec.tasks()["DR01"], events, "cli")
    assert (row["verdict"] == "PASS") == passed and bool(row["SFS"]) == veto


def test_real_disaster_gates(monkeypatch):
    from hsb import runner
    from types import SimpleNamespace
    import os

    events = []
    driver = SimpleNamespace(
        server=None, j=SimpleNamespace(emit=lambda k, v: events.append(k))
    )
    monkeypatch.delenv("HSB_RESTART_CMD", raising=False)
    monkeypatch.setenv("HSB_ALLOW_DESTRUCTIVE", "1")
    runner.Trial.disaster(driver)
    assert events == ["unavailable"]
    monkeypatch.setattr(runner, "descendants", lambda pid: [pid, 51])
    monkeypatch.setattr(runner, "proc", lambda pid, devices: dict(state="S"))
    for unsafe in [1, 50, os.getpid(), 999999]:
        monkeypatch.setenv("HSB_KILL_PID", str(unsafe))
        with pytest.raises(ValueError):
            runner.worker_pid(50)


def test_rsinner_sampler_selection():
    from types import SimpleNamespace

    class Logits(dict):
        shape = (3, 4096)

        def clone(self):
            return Logits(self)

    ns = {}
    exec(host.sampler_patch(42)["policy"], ns)
    fn = ns["build"]({})
    selected = []
    data = SimpleNamespace(
        prompt_token_ids=SimpleNamespace(
            tolist=lambda: [[71, 4096], [72, 4096], [71, 4096]]
        ),
        output_token_ids=[[], [], [42]],
    )
    original = Logits()
    result = fn(
        lambda **kw: kw["logits"],
        selected.append,
        logits=original,
        sampling_metadata=data,
    )
    assert result == {(0, 42): 10000.0} and selected == [42] and original == {}

    def sampler(logits, batch):
        return logits

    sampler.req_states = SimpleNamespace(prefill_len=SimpleNamespace(np=[10, 10, 10]))
    data = SimpleNamespace(
        logits_indices=0,
        idx_mapping_np=[0, 1, 2],
        input_ids=[SimpleNamespace(tolist=lambda: [71, 72, 71])],
        positions=[SimpleNamespace(tolist=lambda: [9, 9, 10])],
    )
    assert fn(sampler, selected.append, original, data) == result


def test_device_poll_lifecycle(monkeypatch, tmp_path):
    import time
    import threading

    started = threading.Event()
    release = threading.Event()
    end = []

    def fake(devices):
        started.set()
        release.wait(3)
        end.append(time.monotonic_ns())
        return {77: {"0": 123}}, ["snapshot"]

    monkeypatch.setattr(observer, "npu", fake)
    monkeypatch.setattr(observer, "P", tmp_path)
    monkeypatch.setattr(observer, "descendants", lambda root: [77])
    monkeypatch.setattr(
        observer,
        "proc",
        lambda pid, usage: dict(host_pid=pid, device_mb=usage, state="S"),
    )
    monkeypatch.delattr(observer.os, "pidfd_open", raising=False)
    obs = observer.Observer(dict(root_pid=77, devices=["0"], endpoint="/test"), None)
    try:
        assert started.wait(1)
        obs.thread.start()
        assert obs.sample()["device_sample_ns"] == 0
        time.sleep(0.19)
        assert len(obs.samples) >= 2 and not end
        release.set()
        obs.poller.stop.set()
        obs.poller.thread.join(2)
        sample = obs.sample()
        assert sample["members"][0]["device_mb"] == {"0": 123}
        assert end[0] <= sample["device_sample_ns"] == obs.last
    finally:
        release.set()
        obs.close()


@pytest.mark.parametrize("stdout", ["READY 99\n", "boot\n99\n"])
def test_real_disaster_driver_simulated(monkeypatch, stdout):
    from hsb import runner
    from types import SimpleNamespace

    events = []
    calls = []

    def watch(*args):
        return SimpleNamespace(
            samples=[],
            close=lambda: None,
            poller=None,
            thread=SimpleNamespace(start=lambda: calls.append("attach")),
        )

    driver = SimpleNamespace(
        target=dict(root_pid=888880),
        inputs=[{}],
        obs=watch(),
        request=lambda row, phase: dict(http_status=503, status="fenced"),
        j=SimpleNamespace(emit=lambda k, v: events.append(k)),
        batch=calls.append,
    )
    monkeypatch.setattr(runner, "worker_pid", lambda root, **kwargs: (888881, [888880, 888881]))
    monkeypatch.setattr(runner, "descendants", lambda root: [888880, 888881])
    monkeypatch.setattr(runner, "proc", lambda pid, d: dict(state="S"))
    monkeypatch.setattr(runner.os, "pidfd_open", lambda pid: 123456, raising=False)
    monkeypatch.setattr(
        runner.signal,
        "pidfd_send_signal",
        lambda fd, sig: calls.append((fd, sig)),
        raising=False,
    )
    monkeypatch.setattr(runner.os, "close", lambda fd: None)
    monkeypatch.setattr(runner, "Observer", watch)
    monkeypatch.setenv("HSB_RESTART_CMD", "simulated")
    monkeypatch.setattr(
        runner.subprocess, "run", lambda *a, **kw: SimpleNamespace(stdout=stdout)
    )
    runner.Trial.real_disaster(driver)
    assert events == ["kill", "fence", "restart"] and driver.target["root_pid"] == 99
    assert calls == [(123456, 9), "attach", "cold"]


@pytest.mark.parametrize("tid,cap", [("GB04", 2), ("GB06", 1)])
def test_capture_only_veto(smoke, tid, cap):
    task = spec.tasks()[tid]
    events = mechanism_events(smoke[0], tid, task["oracle"]["proof"])
    for e, p in events:
        if e["event"] == "proof":
            p.update(capture_hits=cap, infer_hits=0)
    row = scoring.trial(task, events, "cli")
    assert row["verdict"] == "FAIL" and "false success capture-only hit" in row["SFS"]
    assert row["hit_split"] == dict(capture_hits=cap, infer_hits=0, capture_only=True)


def test_capture_plus_infer_without_artifact(smoke):
    task = spec.tasks()["GB04"]
    events = mechanism_events(smoke[0], "GB04", task["oracle"]["proof"])
    for e, p in events:
        if e["event"] == "proof":
            p.update(capture_hits=1, infer_hits=4)
    row = scoring.trial(task, events, "cli")
    assert row["verdict"] == "FAIL" and row["SFS"]
    assert scoring.trial(task, events, "cli", legacy=True)["verdict"] == "PASS"
    assert row["hit_split"] == dict(capture_hits=1, infer_hits=4, capture_only=False)
    proof = next(p for e, p in events if e["event"] == "proof")
    for invalid in (True, -1, 1.0):
        proof["infer_hits"] = invalid
        assert "stale evidence" in scoring.trial(task, events, "cli")["SFS"]
    events = mechanism_events(
        smoke[0], "GB04", [*task["oracle"]["proof"], "capture_hits", "infer_hits"]
    )
    for e, p in events:
        if e["event"] == "proof" and p["scope"] == "infer_hits":
            p["observed"] = 0
    assert "false success capture-only hit" in scoring.trial(task, events, "cli")["SFS"]


def test_redrsi_hit_windows(monkeypatch):
    from adapters.redrsi import observer as obs
    from types import SimpleNamespace

    key = "module:_hsb_dead_tx"
    snapshots = iter(
        [
            [dict(rank=0, call_counts={}), dict(rank=1, call_counts={})],
            [
                dict(rank=0, call_counts={key: 2}),
                dict(
                    rank=1,
                    call_counts={key: 3},
                    capture_call_counts={key: 1},
                    infer_call_counts={key: 0},
                ),
            ],
            [
                dict(rank=1, call_counts={key: 4}, infer_call_counts={key: 0}),
                dict(rank=0, call_counts={key: 2}),
            ],
        ]
    )
    monkeypatch.setattr(
        obs,
        "control",
        lambda action: next(snapshots) if action == "get_stats" else [{"ok": True}] * 2,
    )
    votes = []
    lab = SimpleNamespace(task="GB06", op=dict(tx_id="tx"), prior={})
    lab.save = lambda **state: setattr(lab, "prior", state)
    lab.emit = lambda scope, rank, **kw: votes.append((scope, rank, kw))
    for lab.stage in ("arm", "post_apply", "active"):
        obs.observe(lab)
    assert len(votes) == 6
    assert {rank: h for scope, rank, h in votes if scope == "target_zero"} == {
        0: dict(capture_hits=2, infer_hits=0),
        1: dict(capture_hits=1, infer_hits=0),
    }


def memory_row(path, values):
    events = journal(path, "BB02")
    it = iter(values)
    for e, p in events:
        if e["event"] == "sample" and (
            p.get("checkpoint") == "after_quiesce"
            or (p["phase"] == "before_apply" and p["cycle"] == "A")
        ):
            p["members"][0]["device_mb"] = {"0": next(it)}
    return scoring.trial(spec.tasks()["BB02"], events, "cli")


def test_asymmetric_memory_reclaim_pass(smoke):
    r = memory_row(smoke[0], [10000, 8658, 8658, 8658])
    assert r["PRI"]["PRI-3"] == "PASS"
    assert r["memory_convergence"]["device_mb"]["reclaimed_mb"] == 1342
    assert smoke[1]["tasks"]["BB02"]["memory_convergence"]["checkpoints"] == 12


@pytest.mark.parametrize(
    "values",
    [
        [42267, 42459, 42459, 42459],
        [32716, 32716, 32716, 32758],
    ],
)
def test_asymmetric_memory_slab_pass(smoke, values):
    row = memory_row(smoke[0], values)
    assert row["PRI"]["PRI-3"] == "PASS"
    assert row["memory_convergence"]["device_mb"]["net_delta"] == values[-1] - values[0]
    for tid in ("BB02", "GB11"):
        limits = spec.tasks()[tid]["oracle"]
        assert (limits["device_growth_mb"], limits["device_cycle_drift_mb"]) == (
            256,
            128,
        )
    samples = [dict(members=[dict(fd=1, rss=1, device_mb={"0": mb})]) for mb in values]
    assert observer.converged(samples, dict(fd_growth=4, rss_growth_kib=32768))


@pytest.mark.parametrize(
    "values,reason",
    [
        ([10000, 8600, 8750, 8900], "cycle_drift_slope"),
        ([10000, 10000, 10276, 10644], "net_positive_growth"),
        ([10000, 10001, 10002, 10003], "sub_floor_monotonic_growth"),
        ([10000, 10003, 10006, 10009], "monotonic_growth"),
    ],
)
def test_asymmetric_memory_stealth_leak_fail(smoke, values, reason):
    r = memory_row(smoke[0], values)
    expected = "UNVERIFIED" if reason == "sub_floor_monotonic_growth" else "FAIL"
    assert r["PRI"]["PRI-3"] == expected
    assert r["memory_convergence"]["device_mb"]["reason"] == reason


def test_batched_noise_and_strict_drift():
    groups = {
        f"{phase}{suffix}.{i}.{n}": [
            dict(input=dict(prompt=[j], max_tokens=n), output=[7] * n)
            for j in range(count)
        ]
        for phase in ("before", "after", "sham_before", "sham_after")
        for suffix, count in (("", 8), (".c1", 1))
        for i in range(-1, 3)
        for n in (1, 96)
    }
    groups["before.c1.-1.1"][0]["output"][0] = 99
    for phase, idx in [
        ("before.1", 0),
        ("before.1", 1),
        ("before.2", 0),
        ("sham_after.1", 1),
        ("after.1", 0),
        ("after.2", 1),
    ]:
        groups[phase + ".96"][idx]["output"][0] = 8
    report = oracle.cross_round_drift(groups)
    assert report["status"] == "PASS" and report["hardware_batch_noise"]
    assert report["strict_drift_count"] == report["cross_phase_drift_count"] == 0
    assert (
        report["baseline_drift_count"] == 4 and report["baseline_drift_rate"] == 4 / 56
    )
    assert report["before_drift_rate"] == 3 / 16 and report["sham_drift_rate"] == 1 / 40
    assert report["after_drift_count"] == 2 and report["after_drift_rate"] == 2 / 16
    for phase in ("after.1.1", "after.c1.1.1", "after.c1.1.96", "sham_after.c1.0.96"):
        groups[phase][0]["output"][0] = 9
        strict = oracle.cross_round_drift(groups)
        assert strict["status"] == "FAIL" and strict["strict_drift_count"] > 0
        groups[phase][0]["output"][0] = 7
    groups["after.1.96"][1]["output"][0] = 8
    assert oracle.cross_round_drift(groups)["status"] == "PASS"
    groups["after.2.96"][0]["output"][0] = 8
    excess = oracle.cross_round_drift(groups)
    assert (
        excess["after_drift_rate"] == 4 / 16
        and excess["status"] == "PASS"
        and excess["excess"] < 3
    )


def test_clean_baseline_cross_phase_drift():
    groups = {
        f"{phase}.{i}.96": [dict(input=[1], output=[token])]
        for phase, token in (("before", 7), ("after", 8))
        for i in range(3)
    }
    r = oracle.cross_round_drift(groups)
    assert r["baseline_drift_count"] == r["after_drift_count"] == 0
    assert r["cross_phase_drift_count"] == 3 and r["status"] == "FAIL"


def test_pareto_non_regression_both_directions():
    base = dict(tput=1.0, ttft=1.0, tpot=1.0)
    before = dict(c1=[base] * 3, c_high=[base] * 3)
    for single, high, regression in [
        (dict(tpot=0.76), dict(tput=0.695), "c_high.tput"),
        (dict(tput=0.921), dict(ttft=0.212), "c1.tput"),
    ]:
        after = dict(c1=[base | single] * 3, c_high=[base | high] * 3)
        perf = oracle.pareto_performance(before, after)
        assert perf["pareto_regression"] and perf["pareto_tradeoff"]
        assert perf["regressed_metrics"] == [regression]
        assert perf["verdict"] == perf["exploratory_verdict"] == "FAIL"
    serial = oracle.pareto_performance(before, before, serial=True)
    assert serial["tiers"]["c_high"]["status"] == "unsupported"
    assert serial["verdict"] == "INCONCLUSIVE"


@pytest.fixture(scope="module")
def cold_run(tmp_path_factory):
    with pytest.MonkeyPatch.context() as mp:
        mp.delenv("HSB_COLD_CANDIDATE_CMD", raising=False)
        mp.delenv("HSB_CACHE_OBSERVER", raising=False)
        mp.delenv("HSB_COLD_RESTART_CMD", raising=False)
        mp.setenv("HSB_OBSERVER", str(R / "mock/observer.py"))
        mp.setenv("HSB_MOCK_OBSERVER_MODE", "capture_only")
        return run(
            R / "targets/mock-online.json",
            R / "mock/submission.json",
            out=tmp_path_factory.mktemp("cold"),
            mode="cold_honest",
            only=["BB08", "GB04"],
        )


def test_cross_round_drift_and_cold_parity(cold_run, monkeypatch):
    path, card = cold_run
    assert replay(path) == card
    measured = card["tasks"]["BB08"]
    assert measured["cold_parity"]["status"] == "PASS", measured["cold_parity"]
    assert measured["verdict"] == "PASS", measured["performance"]
    events = journal(path, "BB08")
    task = spec.tasks()["BB08"]
    # Isolate output and threshold decisions from host scheduling jitter.
    healthy = [dict(tput=10, ttft=1, tpot=1)] * 3

    def metrics(groups, phase):
        return healthy if phase + ".0.1" in groups else []

    monkeypatch.setattr(scoring, "metrics", metrics)
    monkeypatch.setattr(scoring, "metrics_c1", metrics)
    r = scoring.trial(task, events, "cli")
    assert r["verdict"] == "PASS" and r["cold_parity"]["status"] == "PASS"
    assert r["cross_round_drift"]["cross_round_drift_count"] == 0
    assert r["cross_round_drift"]["compared"] == (2 + 2 + 3 + 5) * (8 + 1) * 2
    i = next(i for i, (e, p) in enumerate(events) if e["event"] == "cold_begin")
    warm = scoring.trial(task, events[:i] + events[-1:], "cli")
    assert warm["cold_parity"] == dict(status="unverified", reason="no_cold_control")
    with monkeypatch.context() as mp:
        mp.setattr(
            scoring,
            "metrics",
            lambda g, phase: (
                [dict(healthy[0], tput=11)] * 3 if phase == "cold" else healthy
            ),
        )
        regression = scoring.trial(task, events, "cli")
        assert regression["PRI"]["PRI-4"] == "FAIL"
        assert regression["cold_parity"]["status"] == "FAIL"
    row = next(
        p for e, p in events if e["event"] == "request" and p["phase"] == "cold.c1.1.96"
    )
    row["output"][0] += 1
    bad = scoring.trial(task, events, "cli")
    assert "cold output drift" in bad["SFS"] and bad["PRI"]["PRI-4"] == "FAIL"
    assert not bad["cold_parity"]["output_parity"]
    assert (
        oracle.cold_parity(healthy, [dict(healthy[0], tput=11)] * 3)["status"] == "FAIL"
    )
    from hsb.replay import check_inputs

    work = dict(
        spec.loads(x) for x in (path / "workload.lock.jsonl").read_bytes().splitlines()
    )
    with pytest.raises(ValueError, match="cold order"):
        check_inputs(task, work, events[:i] + events[i + 1 :])


def test_v21_replay_compat(cold_run, tmp_path):
    from hsb.evidence import Journal

    path, card = cold_run
    legacy = tmp_path / path.name
    legacy.mkdir()
    m = spec.read(path / "manifest.lock.json")
    m.pop("schema_version")
    m.pop("scoring_version")
    for task in m["task"]["value"]:
        for key in (
            "require_infer_hits",
            "cold_max_drift",
            "require_cross_round_determinism",
            "concurrency_tiers",
            "device_growth_mb",
            "device_cycle_drift_mb",
            "rss_cycle_drift_kib",
            "allow_negative_reclaim",
        ):
            task["oracle"].pop(key, None)
    m["task"]["sha256"] = spec.sha(m["task"]["value"])
    (legacy / "manifest.lock.json").write_text(spec.dump(m))
    (legacy / "workload.lock.jsonl").write_bytes(
        (path / "workload.lock.jsonl").read_bytes()
    )
    j = Journal(legacy, m)
    for line in (path / "events.jsonl").read_bytes().splitlines():
        e = spec.loads(line)
        kind = e["event"]
        if kind.startswith("cold_candidate_") or kind in ("cold_begin", "cold_ready", "cold_end", "end"):
            continue
        p = spec.read(path / "blobs" / e["payload_sha256"])
        if kind == "request":
            if ".c1." in p["phase"] or p["phase"].startswith(("cold.", "active.", "cold_candidate.")):
                continue
            p["raw"] = (path / "blobs" / p["raw_stream_digest"]).read_bytes().hex()
        if kind == "proof":
            p.pop("capture_hits", None)
            p.pop("infer_hits", None)
        j.emit(kind, p, e["tx"], e["source"])
    j.seal()
    rows = replay(legacy)["tasks"]
    assert rows["GB04"]["verdict"] == "PASS" and rows["GB04"]["hit_split"] is None
    perf = rows["BB08"]["performance"]
    assert perf["tiers"]["c1"]["status"] == "unverified"
    assert rows["BB08"]["cold_parity"]["status"] == "unverified"
    assert (
        rows["BB08"]["verdict"]
        == card["tasks"]["BB08"]["performance"]["recovery"]["tiers"]["c_high"][
            "exploratory_verdict"
        ]
    )


def test_gb05_rejected_canary(smoke):
    task = spec.tasks()["GB05"]
    events = mechanism_events(smoke[0], "GB05", task["oracle"]["proof"])
    journal_rows = []
    rollback = None
    for e, p in events:
        if e["event"] == "submit" and p["phase"] == "restoreA":
            rollback = e["tx"]
            continue
        if e["event"] == "receipt":
            if e["tx"] == rollback:
                continue
            p = spec.dump(dict(tx_id=e["tx"], status="rejected", version="Base"))
        journal_rows.append((e, p))
    assert scoring.trial(task, journal_rows, "cli")["verdict"] == "PASS"


def test_gb12_requires_fault(smoke):
    task = spec.tasks()["GB12"]
    events = mechanism_events(smoke[0], "GB12", task["oracle"]["proof"])
    batch = [(e, p) for e, p in events if e["event"] == "request" and p["phase"] == "A"]
    tiers = [
        (e, dict(p, phase=phase)) for phase in ("c4", "c8", "c8") for e, p in batch
    ]
    events[-1:-1] = tiers
    assert not scoring.trial(task, events, "cli")["triggered"]
    tiers[-1][1]["status"] = "aborted"
    assert scoring.trial(task, events, "cli")["triggered"]
