"""Process generation and resource witnesses. Missing device data stays unknown."""

import hashlib
import ipaddress
import stat
import sys
from . import identity as roles
import math
import os
import re
import selectors
import subprocess
import threading
import time
from pathlib import Path
from urllib.parse import urlsplit

P = Path("/proc")


def proc(pid, device):
    p = P / str(pid)
    stat = (p / "stat").read_text().rsplit(")", 1)[1].split()
    if stat[0] == "Z":
        return dict(
            host_pid=pid, state="Z", proc_stat_starttime=int(stat[19]), fd=0, rss=0
        )
    exe = (p / "exe").stat()
    return dict(
        host_boot_id=(P / "sys/kernel/random/boot_id").read_text().strip(),
        pid_ns_inode=(p / "ns/pid").stat().st_ino,
        host_pid=pid,
        proc_stat_starttime=int(stat[19]),
        parent_pid=int(stat[1]),
        maps=len((p / "maps").read_bytes().splitlines()),
        exe_identity=[exe.st_dev, exe.st_ino, os.readlink(p / "exe")],
        cgroup_path=(p / "cgroup").read_text(),
        device_ownership=sorted(device),
        device_mb=device,
        state=stat[0],
        rss=int(stat[21]) * os.sysconf("SC_PAGE_SIZE") // 1024,
        fd=len(os.listdir(p / "fd")),
    )


def descendants(root):
    children = {}
    for p in P.glob("[0-9]*/stat"):
        try:
            children.setdefault(
                int(p.read_text().rsplit(")", 1)[1].split()[1]), []
            ).append(int(p.parent.name))
        except (OSError, IndexError, ValueError):
            continue
    members = [root]
    for pid in members:
        members.extend(children.get(pid, []))
    return sorted(set(members))


_poll = threading.local()


def npu(devices):
    """Select a supported command once per polling thread."""
    requested = set(map(str, devices))
    best = {}, []
    coverage = 0
    for mode in dict.fromkeys((*getattr(_poll, "modes", ()), "proc", "info", "chip")):
        usage, raw = _query(devices, mode)
        if not usage:
            continue
        found = {key.split(".")[0] for table in usage.values() for key in table}
        if requested <= found:
            _poll.modes = (mode,)
            return usage, raw
        if len(requested & found) > coverage:
            best, coverage = (usage, raw), len(requested & found)
    return best


def _query(devices, mode):
    raw = []
    usage = DeviceUsage()
    cmds = (
        [[]]
        if mode == "info"
        else [
            ["-t", "proc-mem", "-i", str(d)] + (["-c", "0"] if mode == "chip" else [])
            for d in devices
        ]
    )
    for args in cmds:
        try:
            s = subprocess.check_output(
                ["npu-smi", "info", *args], timeout=3, stderr=-2, text=True
            )
        except (OSError, subprocess.SubprocessError):
            continue
        if not s.strip() or "does not support input parameter" in s:
            continue
        raw.append(s)
        cur_dev = str(args[args.index("-i") + 1]) if "-i" in args else None
        pid = cpid = chip = None
        for line in s.splitlines():
            dev = re.search(r"NPU\s+ID\s*:\s*(\d+)", line, re.I)
            if dev:
                cur_dev, pid, cpid, chip = dev[1], None, None, None
            chip_id = re.search(r"Chip\s+ID\s*:\s*(\d+)", line, re.I)
            if chip_id:
                chip = chip_id[1]
            cproc = re.search(r"Process\s+id\s+in\s+container\s*:\s*(\d+)", line, re.I)
            if cproc:
                cpid = int(cproc[1])
            elif re.search(r"(?:Process\s*ID|PID)\s*:\s*(\d+)", line, re.I):
                process = re.search(r"(?:Process\s*ID|PID)\s*:\s*(\d+)", line, re.I)
                pid = int(process[1])
            memory = re.search(
                r"Process\s+Memory(?:\s+Usage)?\s*(?:\(\s*Mi?B\s*\))?\s*:\s*(\d+)",
                line,
                re.I,
            )
            if memory and pid is not None and cur_dev is not None:
                key = cur_dev if chip is None else f"{cur_dev}.{chip}"
                usage.setdefault(pid, {})[key] = int(memory[1])
                if cpid is not None:
                    usage.aliases[pid] = cpid
                    usage.setdefault(("container", cpid), {})[key] = int(memory[1])
                pid = cpid = None
            row = re.search(
                r"\|\s*(\d+)(?:\s+(\d+))?\s*\|\s*(\d+)\s*\|[^|]*\|\s*(\d+)\s*(?:Mi?B)?\s*\|(?:\s*(\d+|NA)\s*\|)?",
                line,
                re.I,
            )
            if row:
                device, row_chip, process_id, mb, container_id = row.groups()
                key = device if row_chip is None else f"{device}.{row_chip}"
                usage.setdefault(int(process_id), {})[key] = int(mb)
                if container_id and container_id.isdecimal():
                    usage.aliases[int(process_id)] = int(container_id)
                    usage.setdefault(("container", int(container_id)), {})[key] = int(
                        mb
                    )
    return usage, raw


def outer_pid(pid):
    try:
        status = (P / str(pid) / "status").read_text()
        match = re.search(r"^NSpid:\s*(\d+)", status, re.M)
        if match:
            return int(match[1])
    except OSError:
        pass
    return pid


def no_device_fds(pid):
    try:
        directory = P / str(pid) / "fd"
        for fd in directory.iterdir():
            try:
                link = os.readlink(fd)
            except FileNotFoundError:
                if not directory.is_dir():
                    return None
                continue
            if link.startswith(
                ("/dev/davinci", "/dev/devmm_svm", "/dev/hisi_hdc", "/dev/nvidia")
            ):
                return False
    except OSError:
        return None
    return True


def sockets(pids, endpoint=None):
    found = {}
    for pid in pids:
        try:
            for f in (P / str(pid) / "fd").iterdir():
                try:
                    link = os.readlink(f)
                except FileNotFoundError:
                    continue
                if link.startswith("socket:"):
                    found.setdefault(link[8:-1], []).append(pid)
        except OSError:
            pass
    rows = []
    tables = ("tcp", "tcp6", "unix")
    if endpoint:
        tables = ("tcp", "tcp6") if urlsplit(endpoint).scheme else ("unix",)
    for name in tables:
        try:
            for line in (P / "net" / name).read_text().splitlines()[1:]:
                parts = line.split()
                inode = parts[6 if name == "unix" else 9]
                if inode in found:
                    for owner in found[inode]:
                        rows.append(
                            [
                                owner,
                                name,
                                inode,
                                [parts[3], parts[5], *parts[7:]]
                                if name == "unix"
                                else parts[1:4],
                            ]
                        )
        except OSError:
            pass
    return rows


def listeners(rows, endpoint):
    url = urlsplit(endpoint)
    if not url.scheme:
        return sorted(
            row[:3]
            for row in rows
            if row[1] == "unix"
            and len(row[3]) >= 3
            and row[3][0] == "00010000"
            and row[3][1] == "01"
            and endpoint in row[3][2:]
        )
    port = url.port or (443 if url.scheme == "https" else 80)
    return sorted(
        row[:3]
        for row in rows
        if row[1] != "unix"
        and row[3][-1] == "0A"
        and int(row[3][0].split(":")[-1], 16) == port
    )


def inspect_process_sockets(pid, connections):
    def address(raw):
        host, port = raw.split(":")
        packed = bytes.fromhex(host)
        if sys.byteorder == "little":
            packed = b"".join(packed[i : i + 4][::-1] for i in range(0, len(packed), 4))
        return [str(ipaddress.ip_address(packed)), int(port, 16)]

    clients = []
    listener = False
    for owner, proto, inode, fields in connections:
        if owner != pid:
            continue
        unix = proto == "unix"
        if (unix and fields[:2] == ["00010000", "01"]) or (
            not unix and fields[-1] == "0A"
        ):
            listener = True
            continue
        local = remote = path = None
        if unix:
            path = fields[2] if len(fields) > 2 else None
        else:
            local, remote = map(address, fields[:2])
        clients.append(
            dict(
                proto=proto,
                inode=inode,
                local=local,
                remote=remote,
                state=fields[1 if unix else 2],
                path=path,
            )
        )
    return dict(
        listener_owner=listener,
        client_sockets=clients,
        socket_owner=listener or bool(clients),
    )


def _file_hash(path, cache, identity=None):
    with path.open("rb") as f:
        st = os.fstat(f.fileno())
        if not stat.S_ISREG(st.st_mode) or (
            identity and [st.st_dev, st.st_ino] != identity[:2]
        ):
            raise ValueError("file_identity")
        key = (st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns)
        if key not in cache:
            cache[key] = hashlib.file_digest(f, "sha256").hexdigest()
        after = os.fstat(f.fileno())
        if after.st_ctime_ns != st.st_ctime_ns or not os.path.samestat(st, path.stat()):
            raise ValueError("file_changed")
        return cache[key], bool(st.st_mode & 0o022)


def inspect_entrypoint(pid, member, cache=None):
    cache = {} if cache is None else cache
    root = P / str(pid)
    exe = roles.executable(member)
    info = dict(
        cmdline=[],
        exe_sha256=None,
        exe_writable=None,
        entrypoint=None,
        entrypoint_sha256=None,
        entrypoint_verified=False,
        entrypoint_reject_reason=None,
    )
    try:
        info["exe_sha256"], info["exe_writable"] = _file_hash(
            root / "exe", cache, member["exe_identity"]
        )
        if info["exe_writable"]:
            raise ValueError("writable_executable")
        info["cmdline"] = [exe]
        if roles.interpreter(exe):
            with (root / "cmdline").open("rb") as f:
                argv = f.read(4096).split(b"\0")[:-1]
            script = roles.script_arg([os.fsdecode(a) for a in argv])
            if not script:
                raise ValueError("unsafe_interpreter_invocation")
            info.update(entrypoint=script, cmdline=[exe, script])
            path = root / "root"
            for part in Path(script).parts[1:]:
                path = path / part
                if path.is_symlink() or path.stat().st_mode & 0o022:
                    raise ValueError("unsafe_script_path")
            info["entrypoint_sha256"], writable = _file_hash(path, cache)
            if writable:
                raise ValueError("writable_script")
        if (
            member.get("proc_stat_starttime") is not None
            and int((root / "stat").read_text().rsplit(")", 1)[1].split()[19])
            != member["proc_stat_starttime"]
        ):
            raise ValueError("process_changed")
        info["entrypoint_verified"] = True
    except (OSError, ValueError, IndexError, KeyError) as exc:
        info["entrypoint_reject_reason"] = (
            str(exc) if isinstance(exc, ValueError) else "inspection_unavailable"
        )
    return info


class DeviceUsage(dict):
    """Preserve host/container associations even when namespace PIDs collide."""

    def __init__(self):
        super().__init__()
        self.aliases = {}


def device_inventory(usage, members, devices):
    aliases = getattr(usage, "aliases", {})
    local = {m["host_pid"]: m for m in members}
    hosts = {outer_pid(pid): m for pid, m in local.items()}
    result = []
    for pid, values in usage.items():
        if type(pid) is not int:
            continue
        mb = {k: v for k, v in values.items() if k.split(".")[0] in devices}
        if not mb:
            continue
        alias = aliases.get(pid)
        m = local.get(alias) if alias else hosts.get(pid)
        if m and not alias and ("container", m["host_pid"]) in usage:
            m = None
        gen = None
        if m:
            gen = roles.gen_tuple(m)
        else:
            try:
                gen = roles.gen_tuple(proc(pid, {}))
            except (OSError, ValueError, IndexError):
                pass
        result.append(
            dict(
                pid=pid,
                devices=sorted(mb),
                mb=mb,
                in_tree=bool(m),
                gen=gen,
                container_pid=alias,
                contradiction=bool(
                    m
                    and (
                        m.get("device_checked")
                        or (alias and list(aliases.values()).count(alias) > 1)
                    )
                ),
            )
        )
    return result


class DevicePoller:
    """One device command selection and polling schedule for the whole run."""

    def __init__(self, devices):
        self.devices = devices
        self.stop = threading.Event()
        self.snapshot = ({}, [], 0)
        self.last = 0
        self.thread = threading.Thread(target=self.poll, daemon=True)
        self.thread.start()

    def poll(self):
        while not self.stop.is_set():
            devices, raw = npu(self.devices)
            self.last = time.monotonic_ns()
            self.snapshot = devices, raw, self.last
            if self.stop.wait(10):
                break


class Observer:
    def __init__(self, target, server, poller=None):
        self.target = target
        self.server = server
        self.sel = selectors.DefaultSelector()
        self.v32 = True
        self.opened_gens = {}
        self.exit_gens = set()
        self.exit_times = {}
        self.sealed_gens = set()
        self.hash_cache = {}
        self.audit_snapshot = ({}, [], 0)
        self.exits = set()
        self.opened = set()
        self.stop = threading.Event()
        self.lock = threading.Lock()
        self.owns_poller = not server and poller is None
        self.poller = DevicePoller(target["devices"]) if self.owns_poller else poller
        self.trace = None
        self.trace_buf = b""
        self.known = set()
        trace = os.getenv("HSB_TRACE_PIPE")
        if trace and not server:
            self.trace = os.open(trace, os.O_RDONLY | os.O_NONBLOCK)
        self.samples = []
        self.discovery = None
        if not server and P.is_dir():
            self.discover()
        self.thread = threading.Thread(target=self.watch, daemon=True)

    @property
    def last(self):
        return self.poller.last if self.poller else 0

    def discover(self):
        # The full PID and /proc/net tables can be large on shared hosts.
        # Refresh them on the monitor, outside the sampling lock.
        roots = {
            self.target["root_pid"],
            *self.target.get("identity_policy", {}).get("serving_root_pids", ()),
        }
        pids = sorted({pid for root in roots for pid in descendants(root)})
        self.discovery = (
            pids,
            sockets(pids),
            time.monotonic_ns(),
        )

    def _poll_exits(self):
        if not self.opened_gens:
            return
        for key, _ in self.sel.select(0):
            self.exit_times[key.data] = time.monotonic_ns()
            self.exit_gens.add(key.data)
            self.exits.add(key.data[2])
            self.opened_gens.pop(key.data, None)
            self.sel.unregister(key.fd)
            os.close(key.fd)

    def receipt_exits(self):
        # Take a nonblocking pidfd reading before timestamping the receipt.
        with self.lock:
            self._poll_exits()

    def set_sealed(self, sample):
        self.sealed_gens = {roles.gen_tuple(m) for m in sample["members"]}

    def watch(self):
        due = time.monotonic()
        while not self.stop.wait(max(0, due + 0.05 - time.monotonic())):
            due = time.monotonic()
            try:
                if not self.server:
                    self.discover()
                self.samples.append(self.sample())
            except Exception as e:
                self.samples.append(dict(error=str(e), members=[]))

    def sample(self, *, checkpoint=False):
        with self.lock:
            connections = []
            discovery_ns = None
            if self.server:
                state = self.server.state
                info = state.rpc()
                pids = [info["pid"]]
            else:
                if self.discovery is None:
                    raise RuntimeError("Linux observer unavailable")
                pids, connections, discovery_ns = self.discovery
            time_ns = time.monotonic_ns()
            devices, raw_device, last = (
                self.poller.snapshot if self.poller else ({}, [], 0)
            )
            if checkpoint and not self.server and self.target.get("devices"):
                devices, raw_device = npu(self.target["devices"])
                last = time.monotonic_ns()
                self.audit_snapshot = devices, raw_device, last
            elif self.v32 and self.audit_snapshot[2] > last:
                devices, raw_device, last = self.audit_snapshot
            rows = []
            for pid in pids:
                if self.server:
                    r = dict(
                        host_pid=pid,
                        host_boot_id=None,
                        pid_ns_inode=None,
                        proc_stat_starttime=None,
                        exe_identity="worker",
                        cgroup_path=None,
                        device_ownership=[],
                        state="alive",
                        rss=info["rss"],
                        fd=info["fd"],
                    )
                    r["exec_epoch"] = state.epoch
                    if "rss_override" in info:
                        r["rss"] = info["rss_override"]
                    if "device_mb" in info:
                        r["device_mb"] = info["device_mb"]
                else:
                    try:
                        has_container = any(
                            isinstance(k, tuple) and k[0] == "container"
                            for k in devices
                        )
                        if has_container:
                            usage = devices.get(("container", pid), {})
                        else:
                            host = outer_pid(pid)
                            usage = devices.get(host, {})
                        # Namespace-local PIDs can collide with unrelated host entries.
                        clear_fds = no_device_fds(pid) if usage else None
                        r = proc(pid, {} if clear_fds else usage)
                        gen = roles.gen_tuple(r)
                        if (
                            hasattr(os, "pidfd_open")
                            and gen not in self.opened_gens
                            and gen not in self.exit_gens
                        ):
                            try:
                                fd = os.pidfd_open(pid)
                                try:
                                    if roles.gen_tuple(proc(pid, {})) != gen:
                                        os.close(fd)
                                        continue
                                    self.sel.register(fd, selectors.EVENT_READ, gen)
                                except OSError:
                                    os.close(fd)
                                    raise
                                self.opened.add(pid)
                                self.opened_gens[gen] = fd
                            except OSError:
                                pass
                        if self.v32 and gen not in self.sealed_gens:
                            r.update(inspect_process_sockets(pid, connections))
                            r.update(inspect_entrypoint(pid, r, self.hash_cache))
                            r["device_checked"] = (
                                clear_fds
                                if clear_fds is not None
                                else no_device_fds(pid)
                            )
                            r["device_fd"] = r["device_checked"] is False
                    except OSError:
                        continue
                if not self.server and compiler(r):
                    r["compiler_verified"] = compiler_file(r["exe_identity"], pid)
                    r["device_checked"] = (
                        clear_fds if clear_fds is not None else no_device_fds(pid)
                    )
                    r["socket_owner"] = any(c[0] == pid for c in connections)
                rows.append(r)
            self._poll_exits()
            self.known.update(pids)
            events = []
            if self.trace is not None:
                try:
                    self.trace_buf += os.read(self.trace, 262144)
                except BlockingIOError:
                    pass
                lines = self.trace_buf.split(b"\n")
                self.trace_buf = lines.pop()
                for raw in lines:
                    line = raw.decode(errors="replace")
                    if "LOST" in line or any(
                        int(pid) in self.known
                        for pid in re.findall(r"\bpid=(\d+)", line)
                    ):
                        events.append(line)
            return dict(
                sample_ns=time_ns,
                members=rows,
                exits=sorted(self.exits),
                **(
                    dict(
                        exit_generations=sorted(self.exit_gens, key=str),
                        exit_times=[[g, t] for g, t in self.exit_times.items()],
                        device_pids=device_inventory(
                            devices, rows, self.target.get("devices", ())
                        )
                        if not self.server
                        else [],
                    )
                    if self.v32
                    else {}
                ),
                connections=connections,
                discovery_ns=discovery_ns,
                trace=events,
                listeners=None
                if self.server
                else listeners(connections, self.target["endpoint"]),
                device_raw=raw_device,
                device_sample_ns=last,
                observer_capabilities=dict(
                    pidfd=bool(self.opened),
                    proc=not self.server and P.is_dir(),
                    exec_trace=self.trace is not None,
                    device=bool(devices),
                    socketpair=bool(self.server and not self.server.listener),
                ),
                weight_residency="UNVERIFIED",
            )

    def drain_helpers(self, timeout=30):
        """Keep observations for replay, including helpers still alive at timeout."""
        if getattr(self, "server", None):
            return
        sealed = getattr(self, "sealed_gens", set())
        policy = getattr(self, "target", {}).get("identity_policy", {})
        deadline = time.monotonic() + timeout
        while True:
            self.discover()
            sample = self.sample()
            self.samples.append(sample)
            if not any(
                m.get("state") == "Z"
                or (
                    roles.gen_tuple(m) not in sealed
                    if sealed
                    else compiler(m) or roles.rule_for(m, policy)
                )
                for m in sample["members"]
            ):
                return
            if time.monotonic() >= deadline:
                return
            self.stop.wait(0.1)

    drain_compilers = drain_helpers

    def close(self):
        if self.stop.is_set():
            return
        self.stop.set()
        if self.owns_poller:
            self.poller.stop.set()
        if self.thread.ident is not None:
            self.thread.join()
        for k in list(self.sel.get_map().values()):
            os.close(k.fd)
        self.sel.close()
        if self.trace is not None:
            os.close(self.trace)


compiler = roles.compiler


def compiler_file(identity, pid=None):
    target = P / str(pid) / "exe" if pid is not None else identity[-1]
    try:
        st = os.stat(target)
        return (
            [st.st_dev, st.st_ino] == identity[:2]
            and st.st_uid == 0
            and not st.st_mode & 0o022
        )
    except OSError:
        return False


def separate_helpers(samples, detail=None, *, v30=False):
    """Only remove accounted, short-lived compiler children, never sealed workers."""
    base = {m["host_pid"] for m in samples[0]["members"]}
    children = {}
    clean = []

    def reject(pid, reason):
        if detail is not None:
            detail.update(pid=pid, exe=executables.get(pid), reason=reason)
        return None

    executables = {}
    for s in samples:
        rows = []
        by_pid = {m["host_pid"]: m for m in s["members"]}
        if len(by_pid) != len(s["members"]):
            return reject(None, "duplicate_pid")
        for pid, m in by_pid.items():
            if pid in base:
                rows.append(m)
                continue
            if m.get("state") == "Z":
                if (
                    v30
                    or pid not in children
                    or s.get("phase") == "identity_seal"
                    or s is samples[-1]
                    or m.get("proc_stat_starttime") != children[pid][0][0]
                ):
                    return reject(pid, "zombie")
                continue
            exe = m.get("exe_identity")
            executables[pid] = exe[-1] if isinstance(exe, list) and exe else exe
            if not compiler(m) or m.get("compiler_verified") is not True:
                return reject(pid, "unverified_compiler")
            if v30 and exe[-1] not in ("/usr/bin/clang", "/usr/bin/clang-17"):
                return reject(pid, "unverified_compiler")
            parent = m.get("parent_pid")
            for _ in range(1 if v30 else 8):
                if parent in base:
                    break
                parent = by_pid.get(parent, {}).get("parent_pid")
            else:
                return reject(pid, "untrusted_parent_chain")
            if (
                m.get("device_checked") is not True
                or m.get("device_ownership")
                or m.get("device_mb")
            ):
                return reject(pid, "device_owned_or_unverified")
            if m.get("socket_owner") is not False or any(
                row[0] == pid for row in s.get("listeners") or []
            ):
                return reject(pid, "socket_owned")
            key = (m.get("proc_stat_starttime"), exe)
            if pid in children and children[pid][0] != key:
                return reject(pid, "helper_generation_changed")
            children.setdefault(pid, (key, s["sample_ns"]))
            if len(children) > 64:
                return reject(pid, "helper_count_limit")
            if s.get("phase") == "identity_seal" or s is samples[-1]:
                return reject(pid, "helper_not_drained")
        clean.append(dict(s, members=rows))
    if not children:
        return clean
    exited = set()
    for s in clean:
        lines = []
        for line in s.get("trace", []):
            pid = re.search(r"\bpid=(\d+)", line)
            if not pid or int(pid[1]) not in children or "LOST" in line:
                lines.append(line)
                continue
            child = int(pid[1])
            if "sched_process_exec:" in line:
                if "filename=" + children[child][0][1][-1] not in line.split():
                    return reject(child, "helper_exec_changed")
            elif "sched_process_exit:" in line:
                exited.add(child)
            else:
                lines.append(line)
        s["trace"] = lines
        exited.update(s.get("exits", []))
        for pid, (_, start) in children.items():
            if (
                s["sample_ns"] - start > (5 if v30 else 30) * 1_000_000_000
                and pid not in exited
            ):
                return reject(pid, "helper_timeout")
    missing = children.keys() - exited
    return reject(min(missing), "exit_unverified") if missing else clean


def identity(
    samples,
    contract,
    *,
    legacy=False,
    detail=None,
    v30=False,
    version=None,
    policy=None,
    root_pid=None,
    devices=(),
    tx_windows=(),
    inference_windows=(),
    kill_ns=None,
):
    if version == "3.2":
        verdict = roles.evaluate(
            samples,
            contract,
            policy=policy,
            root_pid=root_pid,
            devices=devices,
            tx_windows=tx_windows,
            inference_windows=inference_windows,
            detail=detail,
            kill_ns=kill_ns,
        )
        if any("workers" in s for s in samples):
            try:
                ranks = [sorted(rank_key(w) for w in s["workers"]) for s in samples]
                if (
                    not ranks[0]
                    or any(keys != ranks[0] for keys in ranks)
                    or any(
                        len({k[index] for k in ranks[0]}) != len(ranks[0])
                        for index in (3, 4, slice(3))
                    )
                ):
                    return False
            except (ValueError, KeyError, TypeError):
                return False
        return verdict

    def group(s):
        return [
            {
                k: v
                for k, v in r.items()
                if k not in ("state", "rss", "fd", "device_mb", "device_ownership")
                and (legacy or k != "maps")
            }
            for r in s["members"]
        ]

    samples = sorted(samples, key=lambda s: s.get("sample_ns", 0))
    if not samples:
        return None
    if any("LOST" in line for s in samples for line in s.get("trace", [])):
        return None
    if contract == "recovery":
        # Exit and a temporary empty process tree are expected during a restart.
        first, last = samples[0], samples[-1]
        if not first["members"] or not last["members"]:
            return None
        if any(row["state"] == "Z" for row in last["members"]):
            return False
        if last.get("listeners") == []:
            return False
        return group(first) != group(last)
    if contract == "resident" and not legacy:
        samples = separate_helpers(samples, detail, v30=v30)
        if not samples:
            return False
        seals = [s for s in samples if s.get("phase") == "identity_seal"]
        if len(seals) > 1:
            return False
        anchor = seals[0] if seals else samples[0]
        initial_workers = None
        for sample in samples:
            if "workers" in sample:
                try:
                    keys = sorted(rank_key(w) for w in sample["workers"])
                except (KeyError, ValueError, TypeError):
                    return False
                if initial_workers is None:
                    initial_workers = keys
                if (
                    not keys
                    or len({k[4] for k in keys}) != len(keys)
                    or len({k[3] for k in keys}) != len(keys)
                    or len({k[:3] for k in keys}) != len(keys)
                    or keys != initial_workers
                ):
                    return False
        if any(("workers" in s) != ("workers" in samples[0]) for s in samples):
            return False
    base_pids = {r["host_pid"] for r in samples[0]["members"]}
    if contract == "resident":
        for sample in samples:
            for line in sample.get("trace", []):
                if "sched_process_exec:" in line or "sched_process_exit:" in line:
                    if detail is not None:
                        match = re.search(r"\bpid=(\d+)", line)
                        filename = re.search(r"\bfilename=(\S+)", line)
                        detail.update(
                            pid=int(match[1]) if match else None,
                            exe=filename[1] if filename else None,
                            reason="unexpected_exec"
                            if "sched_process_exec:" in line
                            else "unexpected_exit",
                        )
                    return False
        for s in samples:
            exited = set(s.get("exits") or []) & base_pids
            if exited:
                if detail is not None:
                    pid = min(exited)
                    exe = next(
                        m.get("exe_identity")
                        for m in samples[0]["members"]
                        if m["host_pid"] == pid
                    )
                    detail.update(
                        pid=pid,
                        exe=exe[-1] if isinstance(exe, list) and exe else exe,
                        reason="worker_exit",
                    )
                return False
        if samples[0].get("listeners") == []:
            return None
        if any(s.get("listeners") != samples[0].get("listeners") for s in samples):
            return False
    if not all(s["members"] for s in samples):
        return None
    if any(r["state"] == "Z" for s in samples for r in s["members"]):
        return False
    if contract == "resident":
        # A cold device cache is unknown, not a change in ownership.
        known = [
            [r.get("device_ownership") for r in s["members"]]
            for s in samples
            if s.get("device_raw")
        ]
        if known and any(row != known[0] for row in known):
            return False
        expected = group(samples[0] if legacy else anchor)
        for s in samples:
            if group(s) != expected:
                if detail is not None:
                    actual = group(s)
                    changed = next((r for r in actual if r not in expected), None)
                    if not changed:
                        changed = next(
                            (r for r in expected if r not in actual), expected[0]
                        )
                    exe = changed.get("exe_identity")
                    detail.update(
                        pid=changed["host_pid"],
                        exe=exe[-1] if isinstance(exe, list) and exe else exe,
                        reason="worker_identity_changed",
                    )
                return False
        return True
    if contract == "elastic":
        anchor = group(samples[0])[0]
        return all(anchor in group(s) for s in samples) and len(
            group(samples[0])
        ) == len(group(samples[-1]))
    return group(samples[-1]) != group(samples[0])


def converged_report(samples, limits, *, legacy=False, devices=(), v30=False):
    unknown = dict(status="unverified", reason="insufficient_checkpoints")
    device = dict(status="unverified", reason="no_device_telemetry")
    extra = {}
    if not legacy and any("checkpoint" in s for s in samples):
        expected = [
            (i, k)
            for i in "ABC"
            for k in ("before_apply", "after_bench", "after_rollback", "after_quiesce")
        ]
        if [(s.get("cycle"), s.get("checkpoint")) for s in samples] != expected:
            if v30:
                return dict(
                    passed=None,
                    status="UNVERIFIED",
                    fd=unknown,
                    rss_kib=unknown,
                    device_mb=device,
                )
            return dict(
                passed=None,
                status="UNVERIFIED",
                device_telemetry_source="none",
                missing_telemetry=[
                    dict(cycle=i, checkpoint=k, device=d, metric="checkpoint")
                    for i, k in expected
                    if not any(
                        s.get("cycle") == i and s.get("checkpoint") == k
                        for s in samples
                    )
                    for d in (devices or [None])
                ],
                fd=unknown,
                rss_kib=unknown,
                device_mb=device,
            )
        extra["checkpoints"] = len(samples)
        extra["maps_delta"] = sum(
            m.get("maps", 0) for m in samples[-1]["members"]
        ) - sum(m.get("maps", 0) for m in samples[0]["members"])

    all_samples = samples
    if extra:
        samples = [samples[0], *samples[3::4]]
    if len(samples) < 4 or any(not s["members"] for s in samples):
        return dict(
            passed=None,
            fd=unknown,
            rss_kib=unknown,
            device_mb=device,
            **(
                {}
                if legacy
                else {"status": "UNVERIFIED"}
                if v30
                else {"status": "UNVERIFIED", "device_telemetry_source": "none"}
            ),
        )

    def measure(totals, cap, slope_cap, divisor=None, floor=0, *, device_metric=False):
        base, *restores = totals
        net = restores[-1] - base
        peak = max(0, max(restores) - base)
        deltas = [b - a for a, b in zip(totals, restores)]
        growth = restores[-1] - restores[0]
        reason = None
        if net > cap or peak > cap:
            reason = "net_positive_growth"
        elif all(d > 0 for d in deltas) and (legacy or v30 or net > floor):
            reason = "monotonic_growth"
        elif device_metric and all(d > 0 for d in deltas):
            reason = "sub_floor_monotonic_growth"
        elif (
            all(d >= 0 for d in deltas[1:]) and growth > slope_cap
            if legacy
            else restores[-1] - min(restores[:-1]) > slope_cap
        ):
            reason = "cycle_drift_slope"
        report = dict(
            passed=None if reason == "sub_floor_monotonic_growth" else reason is None,
            reason=reason,
            net_delta=net,
            peak_pos_delta=peak,
            restore_slope=growth / (len(restores) - 1),
        )
        if divisor:
            report["reclaimed_mb"] = round(max(0, base - min(restores)) / divisor, 2)
        return report

    def totals(key):
        return [sum(m[key] for m in s["members"]) for s in samples]

    fd = measure(
        totals("fd"),
        limits["fd_growth"],
        limits["fd_growth"],
        floor=limits.get("fd_monotonic_floor", 1),
    )
    cap = limits["rss_growth_kib"]
    rss = measure(
        totals("rss"),
        cap,
        limits.get("rss_cycle_drift_kib", cap // 2),
        1024,
        limits.get("rss_monotonic_floor_kib", 1024),
    )
    if not legacy:

        def usage(s):
            result = {}
            invalid = set()
            for m in s["members"]:
                table = m.get("device_mb", {})
                if not isinstance(table, dict):
                    return {}
                invalid.update(set(m.get("device_ownership", ())) - table.keys())
                for d, v in table.items():
                    if type(v) not in (int, float) or not math.isfinite(v) or v < 0:
                        invalid.add(d)
                    else:
                        result[d] = result.get(d, 0) + v
            if invalid and v30:
                return {}
            for d in invalid:
                result[d] = None
            return result

        readings = [usage(s) for s in all_samples]
        checkpoints = bool(extra)
        tables = {"device_mb": readings}
        if checkpoints:
            for key in ("allocated_mb", "reserved_mb"):
                tables[key] = [s.get(key, {}) for s in all_samples]
        expected = set(map(str, devices)) or {
            d.split(".")[0]
            for rows in tables.values()
            for row in rows
            if isinstance(row, dict)
            for d in row
            if isinstance(d, str)
        }
        missing, unexpected = [], set()
        failed = not fd["passed"] or not rss["passed"]
        uncertain = False
        if (
            checkpoints
            and all(readings)
            and all(None not in row.values() for row in readings)
        ):
            extra["peak_device_mb"] = max(sum(d.values()) for d in readings)
        for key, rows in tables.items():
            # HBM may be per chip (0.0, 0.1) while the allocator reports card 0.
            ids = {
                d for r in rows if isinstance(r, dict) for d in r if isinstance(d, str)
            }
            physical = {d.split(".")[0] for d in ids}
            unexpected.update(physical - expected)
            ids.update(expected - physical)
            reports = {}
            for d in sorted(ids) or [None]:
                values = []
                for s, r in zip(all_samples, rows):
                    v = r.get(d) if isinstance(r, dict) else None
                    if type(v) not in (int, float) or not math.isfinite(v) or v < 0:
                        missing.append(
                            dict(
                                cycle=s.get("cycle"),
                                checkpoint=s.get("checkpoint"),
                                device=d,
                                metric=key,
                                error=s.get("telemetry_error"),
                            )
                        )
                        v = None
                    values.append(v)
                if checkpoints:
                    values = [values[0], *values[3::4]]
                if None in values:
                    continue
                reports[d] = measure(
                    values,
                    limits.get("device_growth_mb", 256),
                    limits.get("device_cycle_drift_mb", 128),
                    1,
                    limits.get("device_monotonic_floor_mb", 8),
                    device_metric=True,
                )
                failed |= reports[d]["passed"] is False
                uncertain |= reports[d]["passed"] is None
            if key == "device_mb" and reports:
                worst = min(
                    reports.values(),
                    key=lambda v: (False, None, True).index(v["passed"]),
                )
                device = dict(worst, per_device=reports)
            elif key != "device_mb":
                extra[key] = reports
        if v30:
            # 3.0 required identical keys in all three tables and evaluated
            # device growth only after the entire grid was complete.
            if (
                missing
                or unexpected
                or any(
                    not isinstance(r, dict) or set(r) != set(readings[0])
                    for rows in tables.values()
                    for r in rows
                )
            ):
                device = dict(status="unverified", reason="no_device_telemetry")
                extra.pop("allocated_mb", None)
                extra.pop("reserved_mb", None)
                failed = not fd["passed"] or not rss["passed"]
                uncertain = True
        else:
            sources = []
            if any(readings):
                sources.append("npu-smi")
            if any(
                r
                for k, rows in tables.items()
                if k != "device_mb"
                for r in rows
                if isinstance(r, dict)
            ):
                sources.append("HSB_MEMORY_OBSERVER")
            extra["device_telemetry_source"] = (
                "mock"
                if sources
                and all(s.get("telemetry_source") == "mock" for s in all_samples)
                else "+".join(sources) or "none"
            )
            if uncertain:
                extra["uncertainty_reason"] = "sub_floor_monotonic_growth"
            if unexpected:
                extra["unexpected_devices"] = sorted(unexpected)
            if missing:
                extra["missing_telemetry"] = missing
        passed = (
            False if failed else None if uncertain or missing or unexpected else True
        )
        return dict(
            passed=passed,
            status={True: "PASS", False: "FAIL", None: "UNVERIFIED"}[passed],
            fd=fd,
            rss_kib=rss,
            device_mb=device,
            **extra,
        )
    if all(any(m.get("device_mb") for m in s["members"]) for s in samples):
        usage = [
            sum(sum(m.get("device_mb", {}).values()) for m in s["members"])
            for s in samples
        ]
        device = measure(
            usage,
            limits.get("device_growth_mb", 256),
            limits.get("device_cycle_drift_mb", 128),
            1,
        )
    return dict(
        passed=fd["passed"] and rss["passed"] and device.get("passed", True),
        fd=fd,
        rss_kib=rss,
        device_mb=device,
    )


def converged(samples, limits):
    return converged_report(samples, limits)["passed"]


def rank_key(worker):
    """Process generation and physical device are distinct from parallel indices."""
    key = tuple(
        worker[k]
        for k in (
            "host_id",
            "process_epoch",
            "worker_id",
            "device_uuid",
            "global_rank",
            "tp_rank",
            "dp_rank",
            "pp_rank",
            "ep_rank",
        )
    )
    if any(type(x) not in (str, int) or x == "" for x in key[:4]) or any(
        type(x) is not int or x < 0 for x in key[4:]
    ):
        raise ValueError("invalid rank tuple")
    return key
