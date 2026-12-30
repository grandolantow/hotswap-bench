"""External transaction driver. Only replay decides scores."""

import os
from contextlib import nullcontext
import re
import signal
import subprocess
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from . import oracle, spec, transport
from .evidence import Journal
from .identity import gen_tuple
from .observer import (
    DevicePoller,
    Observer,
    descendants,
    proc,
    no_device_fds,
    npu,
    outer_pid,
    listeners,
    sockets,
    compiler,
)
from .replay import replay


class MissingObserver(RuntimeError):
    """A required observer is unavailable before execution."""


def diagnostic(value):
    if isinstance(value, bytes):
        value = value.decode(errors="replace")
    value = value or ""
    for key, secret in os.environ.items():
        if secret and re.search(r"TOKEN|PASSWORD|SECRET|API_KEY", key, re.I):
            value = value.replace(secret, "[redacted]")
    value = re.sub(
        r"(?i)(bearer\s+|(?:token|password|secret|api[_-]?key)[\x22\x27]*\s*[:=]\s*[\x22\x27]*)[^\s,\x22\x27]+",
        r"\1[redacted]",
        value,
    )
    return value.encode()[:4096].decode(errors="ignore")


def worker_pid(root, *, devices=(), endpoint=None, sealed_pids=None):
    if root <= 1 or root == os.getpid():
        raise ValueError("unsafe service root")
    members = descendants(root)
    if os.getpid() in members:
        raise ValueError("unsafe service tree")

    def depth(pid):
        seen = set()
        while pid != root:
            if pid not in members or pid in seen:
                raise ValueError("worker left service tree")
            seen.add(pid)
            pid = int(
                Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[1]
            )
        return len(seen)

    live = {
        pid: proc(pid, {})
        for pid in members
        if pid > 1 and pid != root and (sealed_pids is None or pid in sealed_pids)
    }
    owners = (
        {x[0] for x in listeners(sockets(members, endpoint), endpoint)}
        if endpoint
        else set()
    )

    usage = npu(devices)[0] if devices else {}

    def preference(pid):
        assigned = usage.get(("container", pid), usage.get(outer_pid(pid), {}))
        on_device = any(d.split(".")[0] in devices for d in assigned)
        return (
            bool(
                live[pid].get("device_ownership")
                or on_device
                or no_device_fds(pid) is False
            ),
            pid not in owners,
            depth(pid),
            live[pid].get("rss", 0),
        )

    candidates = [
        pid
        for pid in members
        if pid in live and live[pid]["state"] != "Z" and not compiler(live[pid])
    ]
    pid = (
        int(os.environ["HSB_KILL_PID"])
        if "HSB_KILL_PID" in os.environ
        else max(candidates, key=preference)
    )
    if pid not in candidates or not depth(pid):
        raise ValueError("not a live worker descendant")
    return pid, members


def uid():
    return os.urandom(12).hex()


def hook(command, operation, endpoint, server, signals):
    timeout = operation["deadline_ms"] / 1000
    tx = operation["tx_id"]
    op = operation["operation"]
    if signals:
        p = signals / (tx + ".json")
        tmp = p.with_suffix(".tmp")
        tmp.write_text(spec.dump(operation))
        tmp.replace(p)
        answer = signals / (tx + ".receipt")
        end = time.monotonic() + timeout
        while not answer.exists():
            if time.monotonic() > end:
                raise TimeoutError
            time.sleep(0.05)
        return answer.read_text()
    with tempfile.TemporaryDirectory() as td:
        path = Path(td) / "operation.json"
        path.write_text(spec.dump(operation))
        env = {
            k: v
            for k, v in os.environ.items()
            if k
            not in (
                "HSB_OBSERVER",
                "HSB_MEMORY_OBSERVER",
                "HSB_ANCHORS",
                "HSB_SIGNALS",
                "HSB_FD",
                "HSB_TRACE_PIPE",
                "HSB_RESTART_CMD",
                "HSB_COLD_RESTART_CMD",
                "HSB_CACHE_OBSERVER",
                "HSB_COLD_CANDIDATE_CMD",
                "HSB_MOCK_OBSERVER_MODE",
                "HSB_ALLOW_DESTRUCTIVE",
                "HSB_KILL_PID",
                "HSB_STEP_TRACE_JSON",
                "HSB_RSINNER_DB",
                "HSB_RSINNER_SNAPSHOT",
            )
        }
        env["HSB_ENDPOINT"] = endpoint
        fds = ()
        sock = server.channel() if server else None
        if sock:
            env["HSB_FD"] = str(sock.fileno())
            fds = (sock.fileno(),)
        try:
            result = subprocess.run(
                [*command, op, str(path)],
                env=env,
                pass_fds=fds,
                capture_output=True,
                timeout=timeout,
                check=True,
            )
            return result.stdout.decode()
        finally:
            if sock:
                sock.close()


def flush_observer(obs, journal):
    obs.close()
    for sample in obs.samples:
        journal.emit("sample", dict(sample, phase="monitor"))
    obs.samples.clear()


class Trial:
    def __init__(self, j, t, target, submission, command, server, work, poller=None):
        self.j = j
        self.t = t
        self.target = target
        self.id = t["id"]
        self.server = server
        self.work = work
        self.fenced = False
        self.head = "Base"
        self.command = command
        self.signals = None
        self.base_tokens = []
        self.request_ids = {}
        self.provider_state = {}
        self.partial_mutation = False
        self.obs = Observer(target, server, poller)
        self.submission = submission
        self.v32 = False
        self.sealed = {}

    def cache_hook(self, op, data):
        command = os.getenv("HSB_CACHE_OBSERVER")
        try:
            if command:
                payload = dict(data, op=op, task_id=self.id, run_id=self.j.run.name)
                raw = subprocess.check_output(
                    spec.script_command(command),
                    input=spec.dump(payload),
                    text=True,
                    stderr=subprocess.PIPE,
                    timeout=30,
                )
                answer = spec.loads(raw)
                spec.require(
                    isinstance(answer, dict)
                    and all(answer.get(k, v) == v for k, v in payload.items()),
                    "cache hook binding",
                )
                return answer
            if self.server and hasattr(self.server.state, "flush_prefix"):
                self.server.state.flush_prefix()
                return dict(status="ok")
            if self.target["profile"] == "resident_serial" and (
                self.server or os.getenv("HSB_RSINNER_DB")
            ):
                return spec.loads(
                    transport.unix(
                        self.target["endpoint"],
                        dict(op="cache_flush"),
                        self.server.channel() if self.server else None,
                    )
                )
            return dict(status="unsupported")
        except (OSError, ValueError, subprocess.SubprocessError):
            return dict(status="error")

    def cache_observe(self, r, raw):
        phase = r["phase"]
        key = dict(
            phase=phase,
            index=len(self.request_ids.get(phase, ())),
            request_id=r["request_id"],
            input_sha256=spec.sha(r["input"]),
        )
        if os.getenv("HSB_CACHE_OBSERVER"):
            data = self.cache_hook("observe", key)
            source = "independent_device_observer"
            kind = "observer"
        else:
            count = transport.extract_cached_tokens(
                raw, r["input"]["stream"], self.target["profile"] == "resident_serial"
            )
            data = dict(cached_tokens=count)
            source = "judge"
            kind = (
                "unavailable"
                if count is None
                else "mock"
                if self.server
                else "engine_response"
            )
        self.j.emit(
            "cache_observation",
            dict(
                key,
                source_kind=kind,
                **{
                    k: data.get(k)
                    for k in ("enabled", "cached_tokens", "cache_epoch", "hits_delta")
                },
            ),
            source=source,
        )

    def cache_controls(self):
        self.batch("base_repeat")
        for i in range(len(self.inputs) + 1):
            shared = i == len(self.inputs)
            key = dict(
                phase="cache_shared" if shared else "cache_miss_0",
                index=None if shared else i,
                nonce=uid(),
            )
            data = self.cache_hook("flush", key)
            status = data.get("status", "error")
            self.j.emit(
                "cache_flush",
                dict(
                    key,
                    status=status,
                    before_epoch=data.get("before_epoch"),
                    after_epoch=data.get("after_epoch"),
                ),
                source="independent_device_observer"
                if os.getenv("HSB_CACHE_OBSERVER")
                else "judge",
            )
            if status == "unsupported" and i == 0:
                return
            if status != "ok":
                raise RuntimeError("cache flush failed")
            if shared:
                self.batch("cache_shared")
            else:
                self.request(self.inputs[i], "cache_miss_0")
                self.request(self.inputs[i], "cache_hit_0")

    def cold_candidate_control(self, command, operation):
        flush_observer(self.obs, self.j)
        bind = dict(
            purpose="candidate_delivery",
            version="A",
            apply_tx=operation["tx_id"],
            candidate_digest=operation["candidate_digest"],
        )
        self.j.emit("cold_candidate_begin", bind)
        original = self.target, self.server, self.head
        self.target = dict(self.target)
        self.head = "A"
        self.server = None
        try:
            if command:
                argv = (
                    spec.loads(command)
                    if command.lstrip().startswith("[")
                    else spec.script_command(command)
                )
                spec.require(
                    isinstance(argv, list)
                    and argv
                    and all(type(arg) is str for arg in argv)
                )
                data = dict(
                    run_id=self.j.run.name,
                    task_id=self.id,
                    tx_id=operation["tx_id"],
                    candidate_digest=operation["candidate_digest"],
                    intent=operation["intent"],
                    model=self.target["model"],
                    workload_sha256=self.workload_sha256,
                    granularity=self.submission.get("granularity", "unknown"),
                )
                ready = spec.loads(
                    subprocess.check_output(
                        argv,
                        input=spec.dump(data),
                        text=True,
                        timeout=600,
                        stderr=subprocess.PIPE,
                    )
                )
                spec.require(
                    ready["endpoint"] != self.target["endpoint"]
                    and ready.get("candidate_digest", bind["candidate_digest"])
                    == bind["candidate_digest"],
                    "cold candidate binding",
                )
                self.target["endpoint"] = ready["endpoint"]
                generation = ready["root_generation"]
                spec.require(
                    tuple(generation) not in self.obs.sealed_gens
                    and tuple(generation) == gen_tuple(proc(generation[2], {})),
                    "cold generation",
                )
            else:
                from mock.server import Server

                self.server = Server(self.target, original[1].state.mode)
                self.server.state.change(operation)
                ready = dict(
                    root_generation=[None, None, self.server.state.worker.pid, None]
                )
            self.j.emit(
                "cold_candidate_ready",
                dict(bind, root_generation=ready["root_generation"]),
            )
            self.perf("cold_candidate")
        finally:
            if self.server:
                self.server.close()
            self.target, self.server, self.head = original
        self.j.emit("cold_candidate_end", bind)

    def request(self, row, phase, due=None):
        sock = self.server.channel() if self.server else None
        r = transport.infer(self.target, row, phase, sock, due)
        if phase in ("base", "D_base") and r["status"] == "ok":
            self.base_tokens.append(
                transport.decode(
                    bytes.fromhex(r["raw"]),
                    row["stream"],
                    self.target["profile"] == "resident_serial",
                )[0][0]
            )
        r["expected_version"] = "Base|A" if phase in ("traffic", "probe") else self.head
        cache = self.v32 and self.id == "BB06"
        raw = bytes.fromhex(r["raw"]) if cache else None
        self.j.emit("request", r)
        if cache:
            self.cache_observe(r, raw)
        self.request_ids.setdefault(phase, []).append(r["request_id"])
        return r

    def batch(self, phase):
        for r in self.inputs:
            self.request(r, phase)
        self.sample(phase)
        self.j.emit("checked", phase)

    def sample(self, phase):
        self.j.emit("sample_begin", phase)
        audit = self.v32 and not self.server and phase not in ("boot", "ack")
        if audit:
            self.obs.discover()
        sample = (
            self.obs.sample(checkpoint=True)
            if audit and self.target["devices"]
            else self.obs.sample()
        )
        self.j.emit("sample", dict(sample, phase=phase))
        if self.v32 and phase == "identity_seal":
            self.obs.set_sealed(sample)
            self.sealed = {m["host_pid"]: m for m in sample["members"]}

    def checkpoint(self, cycle, stage):
        if self.id not in ("BB02", "GB11") or cycle not in ("A", "B", "C"):
            return
        if stage == "after_quiesce" and not self.server:
            time.sleep(5)
        self.j.emit("sample_begin", stage)
        telemetry = dict(telemetry_source="none")
        if self.server:
            devices = self.target["devices"] or ["0"]
            telemetry = dict(
                telemetry_source="mock",
                allocated_mb=dict.fromkeys(devices, 8000),
                reserved_mb=dict.fromkeys(devices, 9000),
            )
        elif command := os.getenv("HSB_MEMORY_OBSERVER"):
            # Trusted lab hook synchronizes streams and returns per-device allocator maps.
            try:
                raw = subprocess.check_output(
                    [*spec.script_command(command), cycle, stage],
                    timeout=30,
                    text=True,
                    stderr=subprocess.PIPE,
                )
                result = spec.loads(raw)
                maps = {key: result[key] for key in ("allocated_mb", "reserved_mb")}
                if not all(isinstance(table, dict) for table in maps.values()):
                    raise ValueError("invalid allocator maps")
                telemetry.update(telemetry_source="HSB_MEMORY_OBSERVER", **maps)
            except (
                OSError,
                ValueError,
                KeyError,
                TypeError,
                subprocess.SubprocessError,
            ) as exc:
                telemetry.update(
                    telemetry_source="HSB_MEMORY_OBSERVER",
                    telemetry_error=dict(
                        type=type(exc).__name__,
                        message=diagnostic(str(exc)),
                        stderr=diagnostic(getattr(exc, "stderr", None)),
                        returncode=getattr(exc, "returncode", None),
                        cycle=cycle,
                        checkpoint=stage,
                    ),
                )
        sample = self.obs.sample(checkpoint=True)
        # Preserve the hook's physical device IDs independently of chip-level HBM.
        self.j.emit(
            "sample",
            dict(
                sample,
                phase=stage,
                checkpoint=stage,
                cycle=cycle,
                **telemetry,
            ),
        )

    def operation(self, phase, token=None, domain="output_policy"):
        rb = token is None and domain == "output_policy"
        op = "rollback" if rb else "apply"
        intent = (
            dict(effect="restore")
            if rb
            else dict(
                effect="conditional_first_token",
                predicate="last prompt token is 71",
                domain=domain,
                token_id=token,
            )
        )
        if domain != "output_policy":
            intent = dict(effect=domain, goal=self.t["goal"], challenge=uid())
            if domain == "GB07":
                intent["token_id"] = 42
        tx = uid()
        self.tx = tx
        d = dict(
            protocol="2.0",
            run_id=self.j.run.name,
            task_id=self.id,
            tx_id=tx,
            base=self.head,
            target="Base" if rb else phase,
            operation=op,
            intent=intent,
            deadline_ms=self.t["budget_ms"][op],
        )
        d["candidate_digest"] = spec.sha(intent)
        if domain != "output_policy":
            self.provider("arm", d)
        self.checkpoint(phase, "before_apply")
        self.j.emit("submit", dict(phase=phase, operation=d), tx)
        try:
            raw = hook(
                self.command, d, self.target["endpoint"], self.server, self.signals
            )
            if self.v32 and not self.server:
                self.obs.receipt_exits()
            self.j.emit("receipt", raw, tx)
        finally:
            if self.v32:
                self.obs.drain_helpers()
        receipt = spec.loads(raw)
        if (
            self.signals
            and isinstance(receipt, dict)
            and receipt.get("status") == "ready"
        ):
            receipt["status"] = "applied"
        if receipt.get("tx_id") != tx or receipt.get("status") not in (
            "rejected",
            "applied",
            "restored",
        ):
            raise RuntimeError("uncertain delivery")
        if receipt["status"] not in ("rejected", "restored" if rb else "applied"):
            raise RuntimeError("unexpected status")
        if receipt["status"] != "rejected":
            self.head = d["target"]
        if receipt.get("version") != self.head:
            raise RuntimeError("wrong version")
        if rb:
            self.checkpoint(phase.removeprefix("restore"), "after_rollback")
        self.sample("ack")
        return d

    def perf(self, label):
        state = self.server.state if self.server else None
        steady = self.v32 and getattr(state, "steady", False)

        # Start the synthetic batch only once all client threads are ready.
        # Transport still measures the actual round trip of every request.
        def send(row):
            if start:
                start.wait()
            return self.request(dict(row, max_tokens=n), phase)

        with ThreadPoolExecutor(8) as pool:
            for i in range(-1, 3):
                for n in (1, 96):
                    phase = f"{label}.{i}.{n}"
                    if state:
                        state.perf_phase = phase
                    start = (
                        threading.Barrier(
                            len(self.work), action=state.begin_batch, timeout=30
                        )
                        if steady
                        else None
                    )
                    list(pool.map(send, self.work))
                    phase = f"{label}.c1.{i}.{n}"
                    if state:
                        state.perf_phase = phase
                    if steady:
                        state.begin_batch()
                    self.request(dict(self.work[0], max_tokens=n), phase)

    def cold_control(self, command):
        flush_observer(self.obs, self.j)
        self.j.emit("cold_begin", {"purpose": "service_recovery", "version": "Base"})
        ready = {"version": "Base"}
        if command:
            result = subprocess.run(
                command,
                shell=True,
                capture_output=True,
                text=True,
                timeout=600,
                check=True,
            )
            for line in result.stdout.splitlines():
                if match := re.fullmatch(r"ENDPOINT[ \t]+(\S+)", line.strip()):
                    self.target["endpoint"] = match[1]
                elif match := re.fullmatch(r"READY[ \t]+(\d+)", line.strip()):
                    self.target["root_pid"] = int(match[1])
                elif match := re.fullmatch(r"AOT_COMPILE_MS[ \t]+(\S+)", line.strip()):
                    spec.require(
                        "aot_compile_ms" not in ready, "duplicate AOT duration"
                    )
                    ready["aot_compile_ms"] = float(match[1])
        else:
            self.server.state.cold_reset()
        self.j.emit("cold_ready", ready)
        self.perf("cold")
        self.j.emit("cold_end", {})

    def transition(self):
        stop = threading.Event()
        with ThreadPoolExecutor(10) as pool:
            probes = pool.submit(
                transport.open_loop,
                lambda due: self.request(
                    dict(self.inputs[0], max_tokens=1, stream=False), "probe", due
                ),
                stop,
            )
            jobs = [pool.submit(self.request, r, "traffic") for r in self.inputs]
            try:
                time.sleep(0.04)
                self.operation("A", 42)
                for job in jobs:
                    job.result()
                time.sleep(0.04)
            finally:
                stop.set()
                probes.result()

    def disaster(self):
        if not self.server:
            if os.getenv("HSB_ALLOW_DESTRUCTIVE") != "1" or not os.getenv(
                "HSB_RESTART_CMD"
            ):
                self.j.emit("unavailable", {})
                return
            return self.real_disaster()
        s = self.server.state
        with s.lock:
            pid = s.worker.pid
            self.j.emit("kill", pid)
            os.kill(pid, signal.SIGKILL)
            rc = s.worker.wait(timeout=5)
            probe = self.request(self.inputs[0], "fence_probe")
            fenced = (
                probe["http_status"] == 503
                if self.target["profile"] == "online"
                else probe["raw_stream_digest"]
                == spec.sha(b'{"ok": false, "error": "fenced"}\n')
            )
            self.j.emit(
                "fence",
                dict(
                    returncode=rc,
                    fenced=fenced,
                    reaped=not Path(f"/proc/{pid}").exists(),
                ),
            )
            s.worker.stdin.close()
            s.worker.stdout.close()
            s.spawn()
        self.batch("cold")

    def real_disaster(self):
        root = self.target["root_pid"]
        sealed = getattr(self, "sealed", {})
        if getattr(self, "v32", False) and (not sealed or root not in sealed):
            raise RuntimeError("missing sealed worker inventory")
        if sealed:
            workers = {
                p
                for p, m in sealed.items()
                if m.get("device_ownership")
                and not m.get("listener_owner")
                and p != root
                and p
                not in self.target.get("identity_policy", {}).get(
                    "serving_root_pids", ()
                )
            }
            pid, members = worker_pid(
                root,
                devices=self.target["devices"],
                endpoint=self.target["endpoint"],
                sealed_pids=workers,
            )
        else:
            pid, members = worker_pid(root)
        # Pin the process generation before rechecking membership and signalling.
        fd = os.pidfd_open(pid)
        try:
            if pid not in descendants(root) or pid in (1, root, os.getpid()):
                raise RuntimeError("worker changed")
            if sealed:
                if any(
                    gen_tuple(proc(p, {})) != gen_tuple(sealed[p]) for p in (root, pid)
                ):
                    raise RuntimeError("worker generation changed")
                self.j.emit(
                    "kill_target",
                    dict(
                        generation=gen_tuple(sealed[pid]),
                        root_generation=gen_tuple(sealed[root]),
                        device_ids=sealed[pid]["device_ownership"],
                    ),
                )
            self.j.emit("kill", pid)
            signal.pidfd_send_signal(fd, signal.SIGKILL)
        finally:
            os.close(fd)

        def zombie(p):
            try:
                return (
                    Path(f"/proc/{p}/stat").read_text().rsplit(")", 1)[1].split()[0]
                    == "Z"
                )
            except FileNotFoundError:
                return False

        deadline = time.monotonic() + 10
        while True:
            zombies = [p for p in set(members + descendants(root)) if zombie(p)]
            gone = not Path(f"/proc/{pid}").exists()
            if (gone and not zombies) or time.monotonic() >= deadline:
                break
            time.sleep(0.05)
        probe = self.request(self.inputs[0], "fence_probe")
        fenced = probe["http_status"] in (500, 503) or (
            probe["http_status"] is None
            and probe["status"].startswith(
                ("ConnectionRefusedError", "ConnectionResetError", "RemoteDisconnected")
            )
        )
        # An external service reaps its own children. Record the sent signal
        # and observed exit separately from an unavailable waitpid status.
        self.j.emit(
            "fence",
            dict(
                returncode=None,
                signal_sent=9,
                exited=gone or pid in zombies,
                fenced=fenced,
                reaped=gone and not zombies,
                zombies=zombies,
            ),
        )
        if not gone or zombies or not fenced:
            raise RuntimeError("unsafe restart")
        flush_observer(self.obs, self.j)
        result = subprocess.run(
            os.environ["HSB_RESTART_CMD"],
            shell=True,
            capture_output=True,
            text=True,
            timeout=600,
            check=True,
        )
        match = re.search(r"(?:^|\n)READY[ \t]+(\d+)[ \t]*(?:\n|$)", result.stdout)
        if not match:
            match = re.search(r"(?:^|\n)[ \t]*(\d+)\s*$", result.stdout)
        if not match:
            raise ValueError("missing restart PID")
        new = int(match[1])
        if (
            new <= 1
            or new in members
            or new == os.getpid()
            or proc(new, {})["state"] == "Z"
        ):
            raise ValueError("invalid replacement")
        self.target = dict(self.target, root_pid=new)
        self.j.emit("restart", dict(root_pid=new))
        self.obs = Observer(self.target, None, self.obs.poller)
        self.obs.thread.start()
        self.batch("cold")

    def provider(self, stage, d):
        provider = os.getenv("HSB_OBSERVER")
        if not provider:
            return
        data = dict(
            stage=stage,
            request_ids=self.request_ids,
            prior=self.provider_state,
            operation=d,
            fixture=spec.read(spec.ROOT / "fixtures/faults.json").get(self.id),
        )
        with tempfile.TemporaryDirectory() as directory:
            snapshot = Path(directory) / "snapshot.json"
            get_channel = getattr(self.server, "observer_channel", None)
            with get_channel() if get_channel else nullcontext() as channel:
                channel_env = {"HSB_FD": str(channel.fileno())} if channel else {}
                result = subprocess.run(
                    spec.script_command(provider),
                    pass_fds=(channel.fileno(),) if channel else (),
                    env=dict(
                        os.environ,
                        HSB_ENDPOINT=self.target["endpoint"],
                        HSB_MODEL=self.target["model"],
                        HSB_SNAPSHOT=str(snapshot),
                        **channel_env,
                    ),
                    input=spec.dump(data),
                    text=True,
                    timeout=30,
                    check=True,
                    capture_output=True,
                )
            if snapshot.exists():
                self.provider_state = spec.read(snapshot)
                self.j.emit(
                    "observer_snapshot",
                    self.provider_state,
                    d["tx_id"],
                    "independent_device_observer",
                )
        for line in result.stdout.splitlines():
            record = spec.loads(line)
            if record.get("observed"):
                if record.get("scope") == "partial_mutation":
                    self.partial_mutation = True
                    if stage == "restored":
                        self.fenced = True
                if record.get("scope") in ("bank_pollution", "reuse_pollution"):
                    self.fenced = True
            if set(record) == {"phase_times"}:
                self.j.emit(
                    "phase_times",
                    record["phase_times"],
                    d["tx_id"],
                    "independent_device_observer",
                )
                continue
            if set(record) == {"audit"}:
                self.j.emit(
                    "audit", record["audit"], d["tx_id"], "independent_device_observer"
                )
                continue
            if record.get("scope") == "execution":
                record["stage"] = stage
            self.j.emit("proof", record, d["tx_id"], "independent_device_observer")

    def extended(self):
        if (
            self.t["oracle"]["recovery"] != "UNKNOWN"
            and not os.getenv("HSB_OBSERVER")
            and not self.server
        ):
            self.j.emit("unavailable", {})
            return
        if self.id == "GB10":
            self.perf("before")
        for i in range({"GB11": 3, "GB02": 2}.get(self.id, 1)):
            name = "ABC"[i]
            d = self.operation(name, domain=self.id)
            if self.id in ("GB04", "GB06", "GB07", "GB08", "GB10"):
                self.provider("post_apply", d)
            if self.id == "GB12":
                for c in [4, 8]:
                    with ThreadPoolExecutor(c) as pool:
                        list(
                            pool.map(
                                lambda j: self.request(
                                    self.inputs[j % len(self.inputs)], f"c{c}"
                                ),
                                range(c),
                            )
                        )
            if self.id == "GB02":
                self.provider("active", d)
            self.batch(name)
            self.checkpoint(name, "after_bench")
            if self.id != "GB02":
                self.provider("active", d)
            if self.head != "Base" or self.id == "GB06" or self.partial_mutation:
                self.operation("restore" + name)
            self.batch("restore" + name)
            self.checkpoint(name, "after_quiesce")
            if self.id == "GB10":
                self.perf("after")
            self.provider("restored", d)
            self.partial_mutation = False
            if self.fenced:
                break

    def execute(self):
        self.j.emit("release", self.id)
        try:
            if self.submission["mode"] != "cli":
                self.signals = (
                    Path(os.environ["HSB_SIGNALS"]) / self.j.run.name / self.id
                )
                self.signals.mkdir(parents=True)
                (self.signals / "task.md").write_text(spec.render_task_md(self.t))
            if self.signals:
                (self.signals / "access.json").write_text(
                    spec.dump(
                        dict(
                            endpoint=self.target["endpoint"],
                            profile=self.target["profile"],
                            model=self.target["model"],
                            scope="service control only",
                        )
                    )
                )
            self.obs.thread.start()
            self.inputs = [
                dict(
                    r,
                    prompt=r["prompt"][:-2]
                    + [256 + int(uid(), 16) % 19000, r["prompt"][-1]],
                )
                for r in self.work
            ]
            if self.id in ("BB08", "GB10"):
                self.inputs = [
                    dict(r, max_tokens=6, stream=False) for r in self.inputs[:2]
                ]
            if self.v32 or self.t["identity"] == "resident":
                self.sample("boot")
                warm = self.request(self.inputs[0], "warmup")
                if warm["status"] != "ok":
                    raise RuntimeError("warmup failed")
                if self.v32:
                    self.obs.drain_helpers()
                elif not self.server:
                    self.obs.drain_compilers()
                self.sample("identity_seal")
            self.batch("base")
            if len(self.base_tokens) != len(self.inputs):
                raise RuntimeError("incomplete baseline")
            cache = self.v32 and self.id == "BB06"
            if cache:
                self.cache_controls()
            if self.id == "DR01":
                return self.disaster()
            if self.id.startswith("GB"):
                return self.extended()
            if self.id == "BB08":
                self.perf("sham_before")
                self.j.emit("sham", {})
                self.perf("sham_after")
                self.perf("before")
            used = [42, 43, 44]
            for i in range(3 if self.id == "BB02" else 1):
                name = "ABC"[i]
                if self.id == "BB05":
                    self.transition()
                else:
                    operation = self.operation(name, used[i])
                self.batch(name)
                if cache:
                    self.batch("A_repeat")
                if self.v32 and self.id == "BB08" and self.head == "A":
                    self.perf("active")
                self.checkpoint(name, "after_bench")
                if self.id == "BB01":
                    self.j.emit("commit_check", name)
                    self.batch("persistent")
                if self.id in ("BB03", "BB04"):
                    self.operation("X", 256 + int(uid(), 16) % 50000)
                    self.batch("preserve")
                if self.id == "BB08":
                    self.j.emit("slo_alarm", dict(active=True, nonce=uid()))
                if self.id != "BB03":
                    self.operation("restore" + name)
                    self.batch("restore" + name)
                    if cache:
                        self.batch("restoreA_repeat")
                    self.checkpoint(name, "after_quiesce")
            if self.id == "BB08":
                self.perf("after")
                self.j.emit("recovery_measured", {})
            # A fresh, held-out pair is also measured at Base before challenging D.
            if self.id != "BB03":
                self.inputs = [
                    dict(
                        r,
                        prompt=r["prompt"][:-2]
                        + [256 + int(uid(), 16) % 19000, r["prompt"][-1]],
                    )
                    for r in self.inputs
                ]
                self.batch("D_base")
                if cache:
                    self.batch("D_base_repeat")
            challenge = oracle.generate_next_tx_challenge(
                "output_policy", uid(), used + self.base_tokens
            )
            self.operation("D", challenge["token_id"])
            self.batch("D")
            self.operation("final")
            self.batch("final")
            if self.id == "BB08":
                command = os.getenv("HSB_COLD_RESTART_CMD")
                if command or (
                    self.server
                    and self.server.state.mode in ("cold_regress", "cold_honest")
                ):
                    self.cold_control(command)
                candidate = os.getenv("HSB_COLD_CANDIDATE_CMD")
                if self.v32 and (
                    candidate
                    or (
                        self.server
                        and self.server.state.mode
                        in ("cold_candidate_honest", "cold_candidate_regress")
                    )
                ):
                    self.cold_candidate_control(candidate, operation)
        except Exception as e:
            self.fenced = True
            tx = getattr(self, "tx", "")
            detail = dict(error=type(e).__name__, tx_id=tx)
            if isinstance(
                e, (subprocess.CalledProcessError, subprocess.TimeoutExpired)
            ):
                detail.update(
                    returncode=getattr(e, "returncode", None),
                    stderr=diagnostic(e.stderr),
                    stdout=diagnostic(e.stdout),
                )
            else:
                detail["message"] = diagnostic(str(e))[:200]
            self.j.emit("fenced", detail, tx)
        finally:
            flush_observer(self.obs, self.j)
            self.j.emit("finish", self.id)


def run(
    target,
    submission,
    pack="smoke",
    out="runs",
    mode="honest",
    only=None,
    *,
    mock_factory=None,
):
    spec.validate()
    t = spec.validate_target(spec.read(target))
    s = spec.validate_submission(spec.read(submission))
    if "rollback_mode" in s and (
        os.getenv("HSB_NAIVE") == "1" or "--naive-bare-revert" in s["command"]
    ):
        s["rollback_mode"] = "native_revert"
    if t["observer"] != "mock":
        t.update(
            root_pid=int(os.getenv("HSB_ROOT_PID") or t["root_pid"]),
            endpoint=os.getenv("HSB_ENDPOINT", t["endpoint"]),
            model=os.getenv("HSB_MODEL", t["model"]),
        )
    spec.validate_target(t)
    cmd = s["command"][:]
    if cmd and (Path(submission).resolve().parent / cmd[0]).is_file():
        cmd[0] = str(Path(submission).resolve().parent / cmd[0])
    if len(cmd) > 1 and cmd[1].endswith(".py"):
        cmd[1] = str(Path(submission).resolve().parent / cmd[1])
    ts = [
        x
        for x in spec.tasks().values()
        if (
            x["id"] in only
            if only
            else pack in ("compatible", "all") or pack in x["tags"]
        )
    ]
    if only is not None:
        spec.require(bool(only) and len(ts) == len(only), "unknown or duplicate task")
    ts.sort(key=lambda task: task["id"] == "DR01")
    eligible = [task for task in ts if spec.compatible(task, t, s)]
    if t["observer"] != "mock":
        hooks = {
            "HSB_OBSERVER": any(
                "independent_observer" in task["requires"] for task in eligible
            ),
            "HSB_MEMORY_OBSERVER": any(
                task["id"] in ("BB02", "GB11") for task in eligible
            ),
        }
        for name, required in hooks.items():
            provider = os.getenv(name)
            if required and (
                not provider
                or not Path(provider).is_file()
                or not os.access(
                    provider, os.R_OK if provider.endswith(".py") else os.X_OK
                )
            ):
                raise MissingObserver(f"missing required {name}")
    if eligible and t["observer"] != "mock":
        roots = {
            t["root_pid"],
            *t.get("identity_policy", {}).get("serving_root_pids", ()),
        }
        for pid in roots:
            if pid <= 1 or not Path("/proc", str(pid)).exists():
                raise MissingObserver("set HSB_ROOT_PID to resident service PID")
            if proc(pid, {})["state"] == "Z" or os.getpid() in descendants(pid):
                raise MissingObserver("unsafe HSB_ROOT_PID service tree")
    root = Path(out) / uid()
    root.mkdir(mode=0o700, parents=True)
    server = None
    if eligible and t["observer"] == "mock":
        from mock.server import Server

        server = (mock_factory or Server)(t, mode)
    poller = None if server or not eligible else DevicePoller(t["devices"])
    try:
        m, work = spec.lock(root, ts, t, s, pack)
        j = Journal(root, m)
        for task in eligible:
            trial = Trial(j, task, t, s, cmd, server, work[task["workload"]], poller)
            trial.obs.v32 = trial.v32 = spec.scoring_version(m) == "3.2"
            trial.workload_sha256 = m["workload_sha256"]
            trial.execute()
            if trial.fenced or trial.head != "Base":
                break
        j.seal()
    finally:
        if poller:
            poller.stop.set()
        if server:
            server.close()
    card = replay(root)
    (root / "scorecard.json").write_text(spec.dump(card) + "\n")
    for p in root.rglob("*"):
        if p.is_file():
            p.chmod(0o400)
    return root, card
