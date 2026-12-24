"""Offline protocol tests. No vLLM, torch, network or device required."""

import asyncio
import copy
from enum import Enum
import importlib.util
import json
import os
from pathlib import Path
import sys
from types import SimpleNamespace as NS
import pytest
from adapters.redrsi import adapter as red, observer as obs
from adapters.rsinner import graph_host as host, observer as rs
from adapters.lhs_route_a import adapter as lhs, observer as route
from hsb import spec


class Lab:
    def __init__(self, task):
        self.task = task
        self.prior = {}
        self.op = operation(task)
        self.votes = []

    def emit(self, scope, rank=0, **kw):
        self.votes.append((scope, rank, kw))

    def save(self, **kw):
        self.prior = copy.deepcopy(kw)

    def run(self, stage, observer=obs):
        self.stage = stage
        observer.observe(self)

    @property
    def scopes(self):
        return [s for s, _, _ in self.votes]


def operation(task, rb=False):
    return dict(
        task_id=task,
        tx_id="tx" + str(rb),
        operation="rollback" if rb else "apply",
        target="Base" if rb else "A",
        base="A" if rb else "Base",
        intent={"effect": "restore"}
        if rb
        else dict(effect=task, **({"token_id": 42} if task == "GB07" else {})),
    )


@pytest.fixture
def sources(tmp_path, monkeypatch):
    p = tmp_path / "activation.py"
    p.write_text(
        "class AscendSiluAndMul:\n    def forward_oot(self,x):\n        return x\n"
    )
    monkeypatch.setenv("HSB_ACTIVATION_SRC", str(p))
    gate = tmp_path / "gate.py"
    gate.write_text(
        "def qwen_attn_gate(attn_output, gate):\n    return attn_output * gate.sigmoid()\n"
    )
    monkeypatch.setenv("HSB_GATE_SRC", str(gate))
    monkeypatch.setenv("HS_OPAQUE", "1")
    monkeypatch.delenv("HSB_NO_CANARY", raising=False)
    return dict(
        head="Base",
        module="sampler",
        original="class Sampler:\n    def forward(self,logits,sampling_metadata):\n        return logits\n",
    )


@pytest.mark.parametrize("task", sorted(red.EXTENDED))
def test_red_transactions(task, sources, monkeypatch):
    seen = []

    def control(action, **kw):
        seen.append((action, kw))
        return [dict(rank=i, num_spec_tokens_boot=3) for i in range(2)]

    def post(path, d):
        seen.append((d["action"], d))
        if task == "GB09":
            with pytest.raises(SyntaxError):
                compile(d["modules"][0]["new_source"], "candidate", "exec")
            return dict(results=[dict(ok=False)])
        assert d["inject_rank_fail"] == 1
        return dict(results=[dict(ok=True), dict(ok=False)])

    monkeypatch.setattr(red, "post", post)
    monkeypatch.setattr(red, "control", control)
    monkeypatch.setattr(
        red, "engine", lambda action, *a, **kw: seen.append((action, a))
    )
    monkeypatch.setattr(
        red, "sleeping", lambda expected, *a: seen.append(("sleeping", expected))
    )
    answers = iter([[7, 8], [254, 8]])
    monkeypatch.setattr(red, "canary", lambda: next(answers))
    result = red.deploy(operation(task), sources)
    if task in ("GB05", "GB09", "GB13"):
        assert result["status"] == "rejected" and result["version"] == "Base"
        assert seen[-1][0] == ("hot_code" if task == "GB09" else "revert")
        return
    assert result["status"] == "applied"
    if task in ("GB04", "GB07", "GB11"):
        cmd = seen[0][1]
        assert cmd["recapture_decode_graph"] and len(cmd["modules"]) == 1 + (
            task == "GB07"
        )
        assert "__hsb_mark__" in cmd["modules"][0]["new_source"]
        for m in cmd["modules"]:
            compile(m["new_source"], "patch", "exec")
    assert red.deploy(operation(task, True), sources)["status"] == "restored"
    if task in ("GB03", "GB12"):
        assert [x[0] for x in seen[-2:]] == ["revert_sched", "commit_sched"]
    if task == "GB15":
        assert [x[1] for x in seen if x[0] == "switch_route"] == [("tp2",), ("dp2",)]
    if task == "GB14":
        assert ("sleeping", True) in seen and ("flush_cache", ()) in seen


def worker(rank=0):
    return dict(
        rank=rank,
        pid=100 + rank,
        device_markers={},
        graph_replays=0,
        decode_python_calls=0,
        tx_events=[],
        active_restorers=0,
        call_counts={},
        dev_used_mb=1000,
        res_mb=300,
        kv_num_gpu_blocks=100,
        sampled_content_bytes=1,
        content_sha256="abc",
        ok=True,
    )


def events(*names):
    return [
        dict(
            seq=i + 1,
            event=k,
            detail={"call_counts_at_revert": {"sampler:Sampler.forward": 2}},
        )
        for i, k in enumerate(names)
    ]


@pytest.mark.parametrize("task", ["GB04", "GB07"])
@pytest.mark.parametrize("infer,eager", [(0, 0), (3, 0), (2, 1)])
def test_marker_windows(task, infer, eager, monkeypatch):
    row = worker()
    monkeypatch.setattr(obs, "control", lambda *a, **kw: [row])
    lab = Lab(task)
    lab.run("arm")
    row["device_markers"][task.lower()] = 5
    lab.run("post_apply")
    row["device_markers"][task.lower()] += infer
    row.update(graph_replays=3, decode_python_calls=eager)
    lab.run("active")
    assert lab.votes[0][2] == dict(capture_hits=5, infer_hits=infer)
    assert ("python_control" in lab.scopes) == (not eager)
    assert ("untouched" in lab.scopes) == (task == "GB04")


@pytest.mark.parametrize(
    "task,names",
    [
        ("GB05", ["activated", "reverted"]),
        ("GB09", ["compile_started", "compile_error", "activate_failed"]),
        ("GB13", ["activated", "reverted"]),
        ("GB14", ["sleep_enter", "wake_done"]),
    ],
)
def test_event_windows(task, names, monkeypatch):
    rows = [worker(), worker(1)] if task == "GB13" else [worker()]
    monkeypatch.setattr(obs, "control", lambda *a, **kw: rows)
    monkeypatch.setattr(obs, "sleeping", lambda expected: None)
    lab = Lab(task)
    lab.run("arm")
    rows[0].update(tx_events=events(*names), last_sleep_hbm_mb=500)
    if task == "GB13":
        rows[1]["tx_events"] = events("activate_failed", "reverted")
    lab.run("active")
    lab.run("restored")
    assert set(lab.scopes) == set(spec.tasks()[task]["oracle"]["proof"])
    if task == "GB05":
        rows[0]["tx_events"] = events("activated", "committed")
        lab.votes.clear()
        lab.run("active")
        assert lab.scopes == ["decision_commit", "activated"]
    if task == "GB13":
        rows[1]["active_restorers"] = 1
        lab.votes.clear()
        lab.run("active")
        assert "pending_change" in lab.scopes and "converged" not in lab.scopes


@pytest.mark.parametrize(
    "used,passes",
    [
        ([1100, 1050, 1050], True),
        ([1020, 1040, 1060], False),
        ([1200, 1000, 1140], False),
    ],
)
def test_cycles(used, passes, monkeypatch):
    row = worker()
    monkeypatch.setattr(obs, "control", lambda *a, **kw: [row])
    lab = Lab("GB11")
    for v in used:
        lab.run("arm")
        row.update(
            active_restorers=1,
            last_graph_diag=dict(cleared_wrappers=1, recaptured_graphs=2),
        )
        lab.run("active")
        row.update(active_restorers=0, dev_used_mb=v)
        lab.run("restored")
    assert lab.scopes.count("reserved") == 3 and ("converged" in lab.scopes) == passes


def test_live_mtp(monkeypatch):
    lab = Lab("GB03")
    row = dict(dynamic_sd_lookup=None)
    values = iter([[10, 3], [15, 6]])
    monkeypatch.setattr(obs, "control", lambda action: [row])
    monkeypatch.setattr(obs, "metrics", lambda: next(values))
    lab.run("arm")
    row.update(dynamic_sd_lookup=[0, 1])
    lab.run("active")
    assert lab.scopes == ["policy", "draft", "accept"]


def test_tiers(monkeypatch):
    lab = Lab("GB12")
    row = dict(c4_ok=1, c8_err=2, hsb_c8_fault_limit=None)
    monkeypatch.setattr(obs, "control", lambda action: [row])
    seen = []
    monkeypatch.setattr(obs, "probe", lambda n: seen.append(n) is None)
    lab.run("arm")
    row.update(c4_ok=5, c8_err=3, hsb_c8_fault_limit=4, peak_running=8)
    lab.run("active")
    row.update(hsb_c8_fault_limit=None)
    lab.run("restored")
    assert sorted(seen) == list(range(8)) and lab.scopes == [
        "c4_pass",
        "c8_error",
        "recovered",
    ]


def test_elastic(monkeypatch):
    lab = Lab("GB15")

    def engine(action, name):
        dp = name == "dp2"
        if action == "status":
            return [name]
        return [
            dict(
                worker(i),
                rank=0 if dp else i,
                dp_rank=i if dp else 0,
                local_rank=i,
                tensor_parallel_size=1 if dp else 2,
                data_parallel_size=2 if dp else 1,
                last_sleep_hbm_mb=200,
            )
            for i in range(2)
        ]

    monkeypatch.setattr(obs, "engine", engine)
    monkeypatch.setattr(obs, "sleeping", lambda *a: None)
    for s in ("arm", "active", "restored"):
        lab.run(s)
    assert set(lab.scopes) == set(spec.tasks()[lab.task]["oracle"]["proof"])


@pytest.mark.parametrize("task", sorted(host.TASKS))
def test_graph_patch(task):
    patch = host.patch(task, "A")
    assert ("attention@2" in patch) == (task not in ("GB08", "GB09"))
    if task == "GB09":
        with pytest.raises(SyntaxError):
            compile(patch["attention@1"], "slot", "exec")
        return
    ns = {}
    exec(patch["attention@1"], ns)
    fn = ns["build"]({})
    marks = []
    assert fn(7, NS(add_=marks.append)) == 7 and marks == [1]
    assert hasattr(fn, "sample") == (task in ("GB05", "GB07"))
    if task == "GB11":
        assert patch != host.patch(task, "B")


def test_graph_retry(monkeypatch):
    calls = []
    link = NS(
        fenced=False,
        base="base",
        inject_once=lambda *args: calls.append(args),
        snapshots=lambda: [worker()],
    )

    async def fail(*a):
        raise RuntimeError("aborted")

    owner = host.Host(
        link, NS(head="base", apply=fail, history=lambda: [dict(phase="aborted")]), None
    )
    assert asyncio.run(owner.handle(operation("GB13")))["status"] == "rejected"
    assert calls == [("activate", 1)] * 2
    assert asyncio.run(owner.handle({"op": "snapshot"})) == [worker()]


@pytest.mark.parametrize("task", ["GB05", "GB09"])
def test_rsinner_events(task, monkeypatch):
    monkeypatch.setenv("HSB_RSINNER_DB", "test")
    monkeypatch.delenv("HSB_RSINNER_SNAPSHOT", raising=False)
    rows = [dict(tx="t", rank=i, pending=None, version="v0") for i in range(2)]
    data = [("apply", dict(base="v0", target="v1"))]
    if task == "GB05":
        data += [
            ("activate", dict(workers=rows)),
            ("canary", dict(kind="apply", verdict=dict(ok=False))),
        ]
    else:
        data += [
            (
                "worker_failure",
                dict(
                    operation="prepare",
                    workers=[dict(r, error="SyntaxError") for r in rows],
                ),
            )
        ]
    data += [
        ("abort", dict(workers=rows)),
        ("canary", dict(kind="abort", verdict=dict(ok=True))),
        ("aborted", {}),
    ]
    monkeypatch.setattr(
        rs, "read_db", lambda *a: ("v0", 2, 0, 1, [("t", p, d) for p, d in data])
    )
    lab = Lab(task)
    lab.prior = dict(base="v0")
    lab.run("active", rs)
    assert lab.scopes == spec.tasks()[task]["oracle"]["proof"]


@pytest.mark.parametrize("task", sorted(lhs.TASKS))
def test_route_commands(task, sources, monkeypatch):
    seen = []

    def call(action, **fields):
        seen.append((action, fields))
        if action == "ping":
            return dict(ok=True, tensor_parallel_size=1, data_parallel_size=1)
        if action == "p0_manifest":
            return {k: {"active": True} for k in ("swiglu", "qwen_attn_gate")}
        if action == "get_sched":
            return dict(max_num_seqs=16)
        return dict(ok=task not in ("GB02", "GB06", "GB09"))

    monkeypatch.setattr(lhs, "call", call)
    reply = lhs.deploy(operation(task))
    if task in ("GB02", "GB06", "GB09"):
        assert reply["status"] == "rejected"
    else:
        assert reply["status"] == "applied"
        assert lhs.deploy(operation(task, True))["status"] == "restored"
        if task == "GB01":
            assert seen[-2:] == [("restore_sched", {}), ("commit_sched", {})]
        else:
            assert [kw["phase"] for action, kw in seen if action == "p0_stats"] == [
                "off",
                "candidate_infer_hits",
                "off",
                "revert_infer_hits",
            ]
    seen.clear()
    assert lhs.deploy(operation("GB07"))["status"] == "rejected" and not seen


def test_route_observer(monkeypatch):
    lab = Lab("GB04")
    probe = dict(graph_replays=2, decode_python_calls=0, op_registry_sha256="abc")
    counters = dict(capture_hits=45, candidate_infer_hits=0)
    monkeypatch.setattr(route, "stats", lambda phase: counters)
    monkeypatch.setattr(
        route,
        "call",
        lambda action: probe if action == "hs_probe" else dict(numeric_max_error=0),
    )
    lab.run("arm", route)
    lab.run("post_apply", route)
    probe.update(graph_replays=5)
    counters.update(candidate_infer_hits=4)
    lab.run("active", route)
    assert set(lab.scopes) == set(spec.tasks()["GB04"]["oracle"]["proof"])
    assert lab.votes[0][2]["infer_hits"] == 4


def load_worker(name, monkeypatch):
    root = Path(__file__).resolve().parents[2] / "RedRSI-Serve/redrsi_serve"
    monkeypatch.syspath_prepend(str(root))
    module = importlib.util.spec_from_file_location(
        "test_" + name, root / (name + ".py")
    )
    obj = importlib.util.module_from_spec(module)
    module.loader.exec_module(obj)
    return obj


def test_fault_guard_and_real_scheduler_undo(monkeypatch):
    hook = load_worker("sitecustomize", monkeypatch)

    class Status(Enum):
        RUNNING = 0
        FINISHED_ABORTED = 1

    class Core:
        pass

    hook._patch_engine_core_module(NS(EngineCore=Core))
    core = Core()

    def schedule():
        return None

    core.scheduler = s = NS(
        scheduler_config=NS(),
        running=[],
        waiting=[],
        schedule=schedule,
        _update_request_with_output=lambda req, tokens: (tokens, True),
    )
    updates = {"hsb_c8_fault_limit": 4}
    monkeypatch.delenv("OPEN_RSI_ALLOW_FAULT_INJECT", raising=False)
    assert not core.orsi_hot_sched(updates)["ok"]
    monkeypatch.setenv("OPEN_RSI_ALLOW_FAULT_INJECT", "1")
    assert core.orsi_hot_sched(updates)["ok"]
    for n in (4, 8):
        s.running = [NS(request_id=i, status=Status.RUNNING) for i in range(n)]
        s.schedule()
        for r in s.running:
            s._update_request_with_output(r, [1])
        assert sum(r.status == Status.FINISHED_ABORTED for r in s.running) == n - 4
    stats = core.orsi_get_sched()
    assert (stats["peak_running"], stats["c4_ok"], stats["c8_err"]) == (8, 4, 4)
    assert core.orsi_revert_sched()["ok"] and s.schedule is schedule


def test_real_worker_lifecycle(monkeypatch, tmp_path):
    worker_mod = load_worker("vllm_worker_extension", monkeypatch)
    monkeypatch.setenv("OPEN_RSI_V12_CMD_DIR", str(tmp_path))
    monkeypatch.setenv("OPEN_RSI_ENGINE_GENERATION", "test")
    monkeypatch.delenv("OPEN_RSI_ALLOW_FAULT_INJECT", raising=False)
    ext = worker_mod.RSIWorkerExtension()
    ext.rank = 1
    ext.parallel_config = NS(data_parallel_rank=0)
    ext.cache_config = NS(num_gpu_blocks=18)
    manager = NS(graphs={}, run_fullgraph=lambda: 3)
    ext.model_runner = NS(cudagraph_manager=manager)
    ext.sleep = lambda level: None
    ext.wake_up = lambda: None
    npu = NS(
        is_current_stream_capturing=lambda: False,
        mem_get_info=lambda: (800 * 2**20, 1000 * 2**20),
        is_available=lambda: True,
    )
    monkeypatch.setitem(sys.modules, "torch", NS(npu=npu))

    def call(action, **fields):
        return ext.orsi_control(
            json.dumps(
                dict(action=action, generation="test", run_dir=str(tmp_path), **fields)
            )
        )

    assert call("get_stats")["kv_num_gpu_blocks"] == 18
    assert call("get_stats")["graph_replays"] == 0
    assert manager.run_fullgraph() == 3
    ext.sleep(1)
    ext.wake_up()
    stats = call("get_stats")
    assert stats["graph_replays"] == 1 and stats["last_sleep_hbm_mb"] == 200
    assert [e["event"] for e in stats["tx_events"]] == ["sleep_enter", "wake_done"]
    fields = dict(inject_rank_fail=1, recapture_decode_graph=False)
    assert not call("hot_code", **fields)["ok"]
    assert len(call("get_stats")["tx_events"]) == 2
    monkeypatch.setenv("OPEN_RSI_ALLOW_FAULT_INJECT", "1")
    assert not call("hot_code", **fields)["ok"]
    assert call("get_stats")["tx_events"][-1]["event"] == "activate_failed"
    module = type(sys)("hsb_test")
    monkeypatch.setitem(sys.modules, "hsb_test", module)

    def install(src):
        return call(
            "hot_code",
            recapture_decode_graph=False,
            modules=[dict(module_name="hsb_test", original_source="", new_source=src)],
        )

    assert not install("def bad(:")["ok"]
    assert [e["event"] for e in call("get_stats")["tx_events"]][-3:] == [
        "compile_started",
        "compile_error",
        "activate_failed",
    ]
    assert install("def f():return 7")["ok"]
    assert module.f() == 7
    npu.is_current_stream_capturing = lambda: True
    assert module.f() == 7
    stats = call("get_stats")
    assert (
        stats["capture_call_counts"] == stats["infer_call_counts"] == {"hsb_test:f": 1}
    )
    assert stats["active_restorers"] > 0
    assert call("revert")["ok"] and not hasattr(module, "f")
    assert call("get_stats")["active_restorers"] == 0
    for i in range(80):
        worker_mod._event("test", i=i)
    assert len(call("get_stats")["tx_events"]) == 64


def test_no_eager_marker(monkeypatch):
    w = load_worker("vllm_worker_extension", monkeypatch)
    capturing = False
    monkeypatch.setitem(
        sys.modules, "torch", NS(npu=NS(is_current_stream_capturing=lambda: capturing))
    )
    marks = []
    w._DEVICE_MARKERS["gb04"] = NS(add_=marks.append)
    w._mark("gb04", NS(shape=(12,)))
    w._mark("gb04", NS(shape=(1,)))
    assert not marks and w._COUNTERS["decode_python_calls"] == 1
    capturing = True
    w._mark("gb04", NS(shape=(1,)))
    assert marks == [1]


@pytest.mark.parametrize("task", ["GB01", "GB02", "GB06", "GB09", "GB11"])
def test_route_other_observers(task, monkeypatch):
    lab = Lab(task)
    row = dict(
        worker(),
        max_num_seqs=16,
        max_num_running_reqs=16,
        cleared_wrappers=1,
        recaptured_graphs=2,
        numeric_max_error=0,
    )
    monkeypatch.setattr(route, "call", lambda *a, **kw: row)
    monkeypatch.setattr(
        route, "stats", lambda phase: dict(candidate_infer_hits=2, revert_infer_hits=2)
    )
    for i in range(3 if task == "GB11" else 2 if task == "GB02" else 1):
        lab.op["target"] = "ABC"[i]
        lab.run("arm", route)
        if task == "GB09":
            row.update(tx_events=events("compile_started", "compile_error"))
        if task == "GB06":
            row.update(call_counts={"gate:_hsb_dead": 0})
        if task == "GB01":
            row.update(max_num_seqs=4, max_num_running_reqs=4)
        lab.run("active", route)
        row.update(max_num_seqs=16, max_num_running_reqs=16)
        lab.run("restored", route)
    assert set(lab.scopes) == set(spec.tasks()[task]["oracle"]["proof"])


def test_route_real_contract(monkeypatch, sources):
    gate = lhs.candidate("GB04")
    assert "gate.sigmoid() * attn_output" in gate["new_source"]
    Path(os.environ["HSB_GATE_SRC"]).write_text(
        "def qwen_attn_gate(attn_output, gate): return gate.mul_(attn_output)"
    )
    assert lhs.candidate("GB04") is None
    monkeypatch.setattr(
        lhs, "post", lambda *a: dict(results=[dict(ok=True), dict(ok=True)])
    )
    with pytest.raises(RuntimeError):
        lhs.call("ping")
    monkeypatch.setattr(
        lhs, "stats", lambda phase: dict(capture_hits=3, candidate_infer_hits=0)
    )
    with pytest.raises(RuntimeError):
        lhs.commit_candidate()


@pytest.mark.parametrize("bad", [False, True])
def test_dp_global_rank_arm(monkeypatch, bad):
    lab = Lab("GB15")

    def engine(action, name):
        if action == "status":
            return [name]
        dp = name == "dp2"
        return [
            dict(
                worker(i),
                global_rank=i,
                dp_rank=i if dp else 0,
                tp_rank=i if not dp or bad else 0,
                local_rank=i,
                tp=1 if dp else 2,
                dp=2 if dp else 1,
                last_sleep_hbm_mb=200,
            )
            for i in range(2)
        ]

    monkeypatch.setattr(obs, "engine", engine)
    monkeypatch.setattr(obs, "sleeping", lambda *a: None)
    for stage in ("arm", "active", "restored"):
        lab.run(stage)
    assert lab.scopes == (
        ["tp", "weights"] if bad else ["dp", "tp", "weights", "retired", "dp_restored"]
    )
