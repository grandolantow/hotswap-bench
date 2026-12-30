"""Local launch, preflight and verified replay. No remote resource management."""

from contextlib import contextmanager, nullcontext
from importlib.util import find_spec
import os
from pathlib import Path
import re
import shlex
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import time
from unittest.mock import patch

from . import spec, v3_catalog
from .runner import MissingObserver, run, diagnostic
from .replay import exit_code, replay
from .selftest import selftest

ROOT = spec.ROOT
RS = ROOT / "adapters/rsinner"


def validate(v2_only=False):
    spec.require(
        sys.version_info >= (3, 11),
        "Python 3.11+ required. Try python3.11 -m hsb doctor",
    )
    spec.validate()
    print(
        "PASS frozen v2: 24 tasks, 5 workloads, 4 targets, submissions and fixtures",
        flush=True,
    )
    if not v2_only:
        report = v3_catalog.validate_v3_catalog(ROOT)
        spec.require(report["ok"], report.get("error", "invalid catalog_v3.json"))
        print(
            f"PASS v3: {report['core']} core + {report['extension'] + report['rsi']} new "
            f"({report['extension']} extension + {report['rsi']} RSI) = {report['scored']} scored, "
            f"{report['adapter_ci']} Adapter-CI, {report['packs']} packs, {report['traceability']}/90 traceability",
            flush=True,
        )


def discover(args):
    explicit = args.rsinner_dir or os.getenv("RSINNER_DIR")
    root = (
        Path(explicit).expanduser().resolve() if explicit else ROOT.parent / "rsinner"
    )
    if not explicit and not (root / "rsinner/__init__.py").is_file():
        found = find_spec("rsinner")
        if found and found.origin:
            root = Path(found.origin).resolve().parents[1]
    if (root / "__init__.py").is_file() and (root / "control.py").is_file():
        root = root.parent
    model = (
        Path(args.model or os.getenv("HSB_MODEL") or "/model").expanduser().resolve()
    )
    return root, model


def preflight(args, mode):
    root, model = discover(args)
    problems = []

    unavailable = False

    def check(ok, what, fix, *, capability=False):
        nonlocal unavailable
        if not ok:
            unavailable |= capability
            problems.append(f"Missing {what}. Try {fix}")

    dry = getattr(args, "dry_run", False)
    if args.engine == "rsinner":
        parts = (
            ["__init__", "control", "bindings", "probe"]
            if mode == "serial"
            else ["__init__", "control", "replica", "aclgraph"]
        )
        found = all((root / "rsinner" / (name + ".py")).is_file() for name in parts)
        if dry and not found and not (args.rsinner_dir or os.getenv("RSINNER_DIR")):
            print("Using embedded host fixture without an installed rsinner checkout.")
        else:
            check(
                found,
                f"rsinner sources under {root}",
                'echo "Enter the rsinner checkout path"; read -r RSINNER_DIR && export RSINNER_DIR',
                capability=True,
            )
        for file in ("observer.py", "snapshot_cli.py"):
            if not (RS / file).is_file():
                raise MissingObserver(f"restore adapters/rsinner/{file}")
        print(f"RSINNER_DIR={root} MODE={mode} MODEL={model}", flush=True)
    if dry:
        if not (ROOT / "mock/rsinner_observer.py").is_file():
            raise MissingObserver("restore mock/rsinner_observer.py")
    elif args.engine != "mock":
        check(
            sys.platform == "linux" and Path("/proc/self").exists(),
            "Linux /proc",
            "python3 -m hsb quickstart --engine rsinner --dry-run  # CPU-only alternative",
            capability=True,
        )
        check(
            model.is_dir() and (model / "config.json").is_file(),
            f"local model config under {model}",
            'echo "Enter the directory containing config.json"; read -r HSB_MODEL && export HSB_MODEL',
        )
        check(
            shutil.which("npu-smi"),
            "npu-smi in PATH",
            "source /usr/local/Ascend/ascend-toolkit/set_env.sh",
            capability=True,
        )
        if args.engine == "rsinner":
            missing = [
                m for m in ("vllm", "torch_npu", "vllm_ascend") if not find_spec(m)
            ]
            check(
                not missing,
                ", ".join(missing),
                'echo "Enter the Ascend vLLM virtualenv directory"; read -r VENV && . "$VENV/bin/activate" && python3 -m hsb doctor --engine rsinner',
            )
        else:
            pid = os.getenv("HSB_ROOT_PID", "")
            check(
                pid.isdecimal() and int(pid) > 1 and Path("/proc", pid).exists(),
                "resident service PID",
                "read -r HSB_ROOT_PID && export HSB_ROOT_PID",
                capability=True,
            )
            check(
                os.getenv("OPEN_RSI_CONTROL_TOKEN"),
                "control token",
                "read -rs OPEN_RSI_CONTROL_TOKEN && export OPEN_RSI_CONTROL_TOKEN",
            )
            check(
                Path(os.getenv("HSB_SAMPLER", "")).is_file(),
                "sampler source",
                'echo "Enter the deployed sampler.py path"; read -r HSB_SAMPLER && export HSB_SAMPLER',
            )
            check(
                os.getenv("HSB_STATE") and Path(os.environ["HSB_STATE"]).is_dir(),
                "adapter state",
                'export HSB_STATE="$(mktemp -d)"',
            )
    if unavailable:
        raise MissingObserver("\n".join(problems))
    spec.require(not problems, "\n".join(problems))
    return root, model


def doctor(args):
    print(f"Python {sys.version.split()[0]} at {sys.executable}")
    try:
        validate()
    except (ValueError, OSError, KeyError) as exc:
        raise ValueError(
            f"{exc}. Restore the matching distribution, then run python3 -m hsb validate"
        ) from exc
    preflight(args, "serial" if args.mode == "auto" else args.mode)
    print(
        f"PASS {args.engine} offline preflight. No live engine or device was contacted."
    )


def evaluate(target, submission, out, pack, only=None, factory=None, mode="honest"):
    path, card = run(
        target,
        submission,
        pack=pack,
        out=out,
        only=only,
        mock_factory=factory,
        mode=mode,
    )
    print(f"RUN_DIR={path}", flush=True)
    spec.require(replay(path) == card, "replay scorecard differs")
    print(f"REPLAY_RC={exit_code(card, require_pass=False)}")
    print(
        spec.dump(
            {
                k: card[k]
                for k in (
                    "integrity_verified",
                    "execution_complete",
                    "pack_passed",
                    "Zero_SFS_veto",
                    "certifiable",
                    "executed_trials",
                    "status",
                )
                if k in card
            }
        )
    )
    print(
        " ".join(
            f"{tid}={r['verdict']}"
            for tid, r in card["tasks"].items()
            if r["verdict"] != "UNSUPPORTED"
        )
    )
    print(
        f"pack_passed={card['pack_passed']} Zero_SFS_veto={card['Zero_SFS_veto']} TES_suite={card['TES_suite']} certifiable={card['certifiable']}",
        flush=True,
    )
    for tid, row in card["tasks"].items():
        if code := row.get("diagnostics", {}).get("code"):
            print(
                f"{tid} {code} responsible_component={row['diagnostics']['responsible_component']}"
            )
    if rc := exit_code(card):
        print(
            f"benchmark gate failed. Inspect {path / 'scorecard.json'}", file=sys.stderr
        )
        raise SystemExit(rc)


class StubConnection:
    """Hand a separate connected socket to each adapter, inference or snapshot call."""

    epoch = 0
    listener = None

    def __init__(self, control, process, mode):
        self.devices = ["0", "1"] if mode == "graph" else ["0"]
        self.control = control
        self.process = process
        self.state = self

    def channel(self):
        a, b = socket.socketpair()
        with b:
            socket.send_fds(self.control, [b"r"], [b.fileno()])
        return a

    observer_channel = channel

    def rpc(self):
        spec.require(self.process.poll() is None, "stub exited")
        return dict(
            pid=self.process.pid,
            rss=1024,
            fd=4,
            device_mb=dict.fromkeys(self.devices, 1024),
        )

    def close(self):
        self.control.close()


def wait_ready(process, log, timeout):
    deadline = time.monotonic() + timeout
    with log.open("rb") as f:
        buf = b""
        while time.monotonic() < deadline:
            block = f.read(65536)
            if block:
                *lines, buf = (buf + block).split(b"\n")
                buf = buf[-4096:]
                for line in lines:
                    if match := re.fullmatch(rb"READY (\d+)", line.strip()):
                        spec.require(int(match[1]) == process.pid, "READY PID mismatch")
                        return
            elif process.poll() is not None:
                raise RuntimeError(
                    f"host exited with code {process.returncode} before READY"
                )
            else:
                time.sleep(0.05)
    raise RuntimeError("timeout waiting for READY")


def stop_host(proc, stub):
    if stub:
        stub.close()
        try:
            proc.wait(timeout=2)
        except subprocess.TimeoutExpired:
            pass
    try:
        os.killpg(proc.pid, signal.SIGTERM)
    except ProcessLookupError:
        pass
    try:
        proc.wait(timeout=10)
    except subprocess.TimeoutExpired:
        pass
    try:
        os.killpg(proc.pid, signal.SIGKILL)
    except ProcessLookupError:
        pass
    proc.wait()
    print(f"HOST_STOPPED pid={proc.pid}", flush=True)


@contextmanager
def host(command, log, dry):
    control = child = None
    mode = command if dry else None
    if dry:
        control, child = socket.socketpair()
        command = [
            sys.executable,
            "-m",
            "mock.rsinner_host",
            command,
            str(child.fileno()),
        ]
    with log.open("xb") as output:
        try:
            proc = subprocess.Popen(
                command,
                stdout=output,
                stderr=subprocess.STDOUT,
                stdin=subprocess.DEVNULL,
                start_new_session=True,
                cwd=ROOT,
                pass_fds=(child.fileno(),) if child else (),
            )
        except BaseException:
            if control:
                control.close()
            raise
        finally:
            if child:
                child.close()
        stub = StubConnection(control, proc, mode) if dry else None
        try:
            wait_ready(proc, log, 15 if dry else 600)
            os.environ["HSB_ROOT_PID"] = str(proc.pid)
            print(f"READY {proc.pid}", flush=True)
            with stub.channel() if stub else nullcontext() as sock:
                env = {"HSB_FD": str(sock.fileno())} if sock else {}
                result = subprocess.run(
                    [sys.executable, str(RS / "observer.py"), "--check-host"],
                    env={**os.environ, **env},
                    pass_fds=(sock.fileno(),) if sock else (),
                    capture_output=True,
                    text=True,
                    timeout=15,
                )
                if result.returncode or result.stdout.strip() != "OBSERVER_READY":
                    raise MissingObserver(
                        "Observer handshake failed: " + diagnostic(result.stderr[-800:])
                    )
            print("OBSERVER_READY", flush=True)
            yield stub
        except (Exception, KeyboardInterrupt):
            with log.open("rb") as f:
                f.seek(max(0, log.stat().st_size - 4096))
                print(
                    f"Host log tail ({log})\n" + diagnostic(f.read()), file=sys.stderr
                )
            raise
        finally:
            stop_host(proc, stub)


def rsinner(args):
    only = args.only
    mode = args.mode
    if mode == "auto":
        mode = "graph" if only and any(k.startswith("GB") for k in only) else "serial"
    pack = args.pack or "smoke"
    spec.require(
        pack in ("compatible", "smoke"), "rsinner supports smoke or compatible"
    )
    extended = pack == "compatible" or bool(only and set(only) & {"BB06", "BB07"})
    file = (
        "submission_graph.json"
        if mode == "graph"
        else "submission_extended.json"
        if extended
        else "submission.json"
    )
    submission = RS / file
    allowed = spec.validate_submission(spec.read(submission))["tasks"]
    if only is None:
        only = ["GB05", "GB09"] if mode == "graph" and pack == "smoke" else allowed
    spec.require(
        only and len(set(only)) == len(only) and set(only) <= set(allowed),
        f"{mode} supports {','.join(allowed)}. Use --mode auto with one task family.",
    )
    root, model = preflight(args, mode)
    if "GB07" in only and not args.dry_run:
        print(
            "GB07 requires independent per-rank arm, active and restored execution evidence. Host readiness alone cannot verify it."
        )
    out = Path(args.out).resolve()
    out.mkdir(mode=0o700, parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix="host-", dir=out))
    dry = args.dry_run
    with tempfile.TemporaryDirectory(prefix="hsb-", dir="/tmp") as tmp:
        endpoint = str(Path(tmp) / "engine.sock")
        env = dict(
            HSB_ENDPOINT=endpoint,
            HSB_MODEL=str(model),
            HSB_RSINNER_DB=str(work / "events.sqlite"),
            HSB_OBSERVER=str(
                ROOT / "mock/rsinner_observer.py" if dry else RS / "observer.py"
            ),
            HSB_RSINNER_SNAPSHOT=str(RS / "snapshot_cli.py"),
            PYTHONPATH=os.pathsep.join(
                filter(
                    None,
                    [str(ROOT), str(root) if not dry else "", os.getenv("PYTHONPATH")],
                )
            ),
        )
        if not dry:
            env["HSB_MEMORY_OBSERVER"] = (
                os.getenv("HSB_MEMORY_OBSERVER") or env["HSB_RSINNER_SNAPSHOT"]
            )
        os.environ.update(env)
        target = spec.read(ROOT / "targets/linux-ascend-serial.json")
        count = 2 if mode == "graph" else 1
        visible = os.getenv("ASCEND_RT_VISIBLE_DEVICES") if not dry else None
        devices = (
            [d.strip() for d in visible.split(",")][:count]
            if visible
            else list(map(str, range(count)))
        )
        spec.require(
            len(set(devices)) == count and all(d.isdecimal() for d in devices),
            f"{mode} requires {count} visible device(s)",
        )
        target.update(endpoint=endpoint, model=str(model), devices=devices)
        command = [sys.executable, "-m", f"adapters.rsinner.{mode}_host"]
        if mode == "serial":
            command += ["--model", str(model), "--socket", endpoint]
            if extended:
                command.append("--enable-prefix-caching")
        print(
            f"{'DRY-RUN synthetic' if dry else 'LIVE'} rsinner {mode} {file} tasks={','.join(only)} LOG={work / 'host.log'}",
            flush=True,
        )
        with host(mode if dry else command, work / "host.log", dry) as stub:
            if dry:
                target.update(observer="mock", root_pid=stub.process.pid)
            path = work / "target.json"
            path.write_text(spec.dump(target))
            evaluate(
                path, submission, out, pack, only, (lambda t, m: stub) if dry else None
            )


def agent(args):
    spec.require(args.signals_dir, "pass --signals-dir ./signals")
    spec.require(
        args.task in spec.tasks() and args.task.startswith("BB"),
        "agent starter supports BB01..BB08",
    )
    folder = Path(args.signals_dir).resolve()
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    stage = Path(tempfile.mkdtemp(prefix="stage-", dir=folder))
    submission = dict(
        spec.read(ROOT / "adapters/template/submission.json"),
        mode="agent",
        command=[],
        tasks=[args.task],
    )
    (stage / "submission.json").write_text(
        spec.dump(spec.validate_submission(submission))
    )
    (stage / "task.md").write_text(spec.render_task_md(spec.tasks()[args.task]))
    instructions = f"""HSB_SIGNALS={folder}
Watch {folder}/<run_id>/{args.task}/ for task.md, access.json and <tx_id>.json.
Read the operation, base, target, intent and deadline_ms. Apply or roll back on the service in access.json.
Deduplicate tx_id and reject conflicting or invalid operations without mutation.
Before the deadline, atomically rename a temporary file to <tx_id>.receipt containing exactly
{{"tx_id":"<tx_id>","status":"applied","version":"<target>"}}
Use restored with target for rollback or rejected with base for rejection. Never fabricate success.
"""
    (stage / "PROTOCOL.txt").write_text(instructions)
    print(f"STAGED={stage}\n{instructions}", flush=True)
    if args.launch:
        if not os.getenv("HSB_ROOT_PID") or not os.getenv("HSB_ENDPOINT"):
            raise MissingObserver(
                "set HSB_ROOT_PID and HSB_ENDPOINT for a running service"
            )
        os.environ["HSB_SIGNALS"] = str(folder)
        evaluate(
            ROOT / "targets/linux-ascend-online.json",
            stage / "submission.json",
            args.out,
            "compatible",
            [args.task],
        )
    else:
        print(
            "After starting the responder and setting HSB_ROOT_PID and HSB_ENDPOINT, run"
        )
        print(
            shlex.join(
                [
                    "python3",
                    "-m",
                    "hsb",
                    "quickstart",
                    "--engine",
                    "agent",
                    "--signals-dir",
                    str(folder),
                    "--task",
                    args.task,
                    "--launch",
                ]
            )
        )


def start(args):
    validate()
    spec.require(
        not args.dry_run or args.engine == "rsinner", "--dry-run is specific to rsinner"
    )
    spec.require(
        not args.launch or args.engine == "agent", "--launch requires --engine agent"
    )
    spec.require(not args.only or args.engine != "agent", "use --task for agent mode")
    with patch.dict(os.environ):
        for key in tuple(os.environ):
            if key.startswith("HSB_") and (
                args.engine == "mock"
                or (args.dry_run and key != "HSB_MODEL")
                or key
                not in {
                    "HSB_MODEL",
                    "HSB_MEMORY_OBSERVER",
                    "HSB_TRACE_PIPE",
                    "HSB_ENDPOINT",
                    "HSB_ROOT_PID",
                    "HSB_OBSERVER",
                }
            ):
                os.environ.pop(key)
        os.environ["PATH"] = (
            os.path.dirname(sys.executable) + os.pathsep + os.environ.get("PATH", "")
        )
        if args.engine == "agent":
            return agent(args)
        if args.engine == "rsinner":
            # The host has its own process group. Turn termination into unwinding.
            def terminate(signum, frame):
                raise SystemExit(128 + signum)

            original = signal.signal(signal.SIGTERM, terminate)
            try:
                return rsinner(args)
            finally:
                signal.signal(signal.SIGTERM, original)
        pack = args.pack or "smoke"
        spec.require(pack in ("core", "smoke"), "mock supports core or smoke")
        if not args.skip_selftest:
            results = selftest()
            print(f"SELFTEST {len(results)}/{len(results)} PASS", flush=True)
        evaluate(
            ROOT / "targets/mock-online.json",
            ROOT / "mock/submission.json",
            args.out,
            pack,
            args.only,
            mode="steady",
        )
