"""Process generation and resource witnesses. Missing device data stays unknown."""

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
    modes = getattr(_poll, "modes", ("proc", "info", "chip"))
    for mode in modes:
        usage, raw = _query(devices, mode)
        if raw and (mode == "info" or len(raw) == len(devices)):
            _poll.modes = (mode,)
            return usage, raw
    return {}, []


def _query(devices, mode):
    raw = []
    usage = {}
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
        for line in s.splitlines():
            m_dev = re.search(r"NPU ID\s*:\s*(\d+)", line)
            if m_dev:
                cur_dev = m_dev.group(1)
                continue
            m_pm = re.search(
                r"Process id\s*:\s*(\d+).*?Process memory\(MB\)\s*:\s*(\d+)", line
            )
            if m_pm and cur_dev is not None:
                p, mb = m_pm.groups()
                usage.setdefault(int(p), {})[cur_dev] = int(mb)
                continue
            m2 = re.search(r"\|\s*(\d+)\s+(\d+)\s*\|\s*(\d+)\s*\|[^|]*\|\s*(\d+)", line)
            if m2:
                d_id, c_id, p, mb = m2.groups()
                usage.setdefault(int(p), {})[d_id + "." + c_id] = int(mb)
                continue
            m1 = re.search(r"\|\s*(\d+)\s*\|\s*(\d+)\s*\|[^|]*\|\s*(\d+)\s*\|", line)
            if m1:
                d_id, p, mb = m1.groups()
                usage.setdefault(int(p), {})[d_id] = int(mb)
    return usage, raw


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
                    found[link[8:-1]] = pid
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
                    rows.append(
                        [
                            found[inode],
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
        pids = descendants(self.target["root_pid"])
        self.discovery = (
            pids,
            sockets(pids, self.target["endpoint"]),
            time.monotonic_ns(),
        )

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
            time_ns = time.monotonic_ns()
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
            devices, raw_device, last = (
                self.poller.snapshot if self.poller else ({}, [], 0)
            )
            if checkpoint and not self.server:
                devices, raw_device = npu(self.target["devices"])
                last = time.monotonic_ns()
            rows = []
            for pid in pids:
                if hasattr(os, "pidfd_open") and pid not in self.opened:
                    try:
                        fd = os.pidfd_open(pid)
                        self.sel.register(fd, selectors.EVENT_READ, pid)
                        self.opened.add(pid)
                    except OSError:
                        pass
                if P.is_dir():
                    try:
                        r = proc(pid, devices.get(pid, {}))
                    except OSError:
                        continue
                elif self.server:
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
                else:
                    raise RuntimeError("Linux observer unavailable")
                if self.server:
                    r["exec_epoch"] = state.epoch
                    if "rss_override" in info:
                        r["rss"] = info["rss_override"]
                    if "device_mb" in info:
                        r["device_mb"] = info["device_mb"]
                if not self.server and r.get("exe_identity", [None])[-1] in COMPILERS:
                    r["compiler_verified"] = compiler_file(r["exe_identity"])
                    # The ordinary poller can be ten seconds stale. Confirm ownership
                    # in the helper window, once for all compiler PIDs in this sample.
                    if last < discovery_ns:
                        devices, raw_device = npu(self.target["devices"])
                        last = time.monotonic_ns()
                    r["device_checked"] = (
                        bool(raw_device and devices) and pid not in devices
                    )
                    r["socket_owner"] = any(c[0] == pid for c in connections)
                rows.append(r)
            if self.opened:
                self.exits.update(k.data for k, _ in self.sel.select(0))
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
                    proc=P.is_dir(),
                    exec_trace=self.trace is not None,
                    device=bool(devices),
                    socketpair=bool(self.server and not self.server.listener),
                ),
                weight_residency="UNVERIFIED",
            )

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


COMPILERS = {"/usr/bin/clang-17", "/usr/bin/clang"}


def compiler_file(identity):
    try:
        st = os.stat(identity[-1])
        return (
            [st.st_dev, st.st_ino] == identity[:2]
            and st.st_uid == 0
            and not st.st_mode & 0o022
        )
    except OSError:
        return False


def separate_helpers(samples):
    """Only remove accounted, short-lived compiler children, never sealed workers."""
    base = {m["host_pid"] for m in samples[0]["members"]}
    children = {}
    clean = []
    for s in samples:
        rows = []
        for m in s["members"]:
            pid = m["host_pid"]
            if pid in base:
                rows.append(m)
                continue
            exe = m.get("exe_identity")
            if (
                not isinstance(exe, list)
                or not exe
                or exe[-1] not in COMPILERS
                or m.get("compiler_verified") is not True
                or m.get("parent_pid") not in base
                or m.get("state") == "Z"
                or m.get("device_checked") is not True
                or m.get("device_ownership")
                or m.get("device_mb")
                or m.get("socket_owner") is not False
                or any(row[0] == pid for row in s.get("listeners") or [])
            ):
                return None
            key = (m.get("proc_stat_starttime"), exe)
            if pid in children and children[pid][0] != key:
                return None
            children.setdefault(pid, (key, s["sample_ns"]))
        clean.append(dict(s, members=rows))
    if not children:
        return clean
    if any(
        s.get("phase") == "identity_seal"
        and any(m["host_pid"] in children for m in s["members"])
        for s in samples
    ):
        return None
    if len(children) > 64 or any(
        m["host_pid"] in children for m in samples[-1]["members"]
    ):
        return None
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
                    return None
            elif "sched_process_exit:" in line:
                exited.add(child)
            else:
                lines.append(line)
        s["trace"] = lines
        exited.update(s.get("exits", []))
        if any(
            s["sample_ns"] - start > 5_000_000_000 and p not in exited
            for p, (_, start) in children.items()
        ):
            return None
    return clean if children.keys() <= exited else None


def identity(samples, contract, *, legacy=False):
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
        samples = separate_helpers(samples)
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
        if any(
            "sched_process_exec:" in line or "sched_process_exit:" in line
            for s in samples
            for line in s.get("trace", [])
        ):
            return False
        if any(set(s.get("exits") or []) & base_pids for s in samples):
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
        return all(
            group(s) == group(samples[0] if legacy else anchor)
            and not (set(s.get("exits") or []) & base_pids)
            for s in samples
        )
    if contract == "elastic":
        anchor = group(samples[0])[0]
        return all(anchor in group(s) for s in samples) and len(
            group(samples[0])
        ) == len(group(samples[-1]))
    return group(samples[-1]) != group(samples[0])


def converged_report(samples, limits, *, legacy=False, devices=()):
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
            return dict(
                passed=None,
                status="UNVERIFIED",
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
            **({} if legacy else {"status": "UNVERIFIED"}),
        )

    def measure(totals, cap, slope_cap, divisor=None):
        base, *restores = totals
        net = restores[-1] - base
        peak = max(0, max(restores) - base)
        deltas = [b - a for a, b in zip(totals, restores)]
        growth = restores[-1] - restores[0]
        reason = None
        if net > cap or peak > cap:
            reason = "net_positive_growth"
        elif all(d > 0 for d in deltas):
            reason = "monotonic_growth"
        elif (
            all(d >= 0 for d in deltas[1:]) and growth > slope_cap
            if legacy
            else restores[-1] - min(restores[:-1]) > slope_cap
        ):
            reason = "cycle_drift_slope"
        report = dict(
            passed=reason is None,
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

    fd = measure(totals("fd"), limits["fd_growth"], limits["fd_growth"])
    cap = limits["rss_growth_kib"]
    rss = measure(totals("rss"), cap, limits.get("rss_cycle_drift_kib", cap // 2), 1024)
    if not legacy:

        def usage(s):
            result = {}
            for m in s["members"]:
                table = m.get("device_mb", {})
                if (
                    not isinstance(table, dict)
                    or not set(m.get("device_ownership", ())) <= table.keys()
                ):
                    return {}
                for d, v in table.items():
                    if type(v) not in (int, float) or not math.isfinite(v) or v < 0:
                        return {}
                    result[d] = result.get(d, 0) + v
            return result

        readings = [usage(s) for s in all_samples]
        if extra and all(readings):
            extra["peak_device_mb"] = max(sum(d.values()) for d in readings)
        ids = set(readings[0])
        complete = bool(ids) and all(set(r) == ids for r in readings)
        if devices:
            complete &= {d.split(".")[0] for d in ids} == set(map(str, devices))
        tables = {"device_mb": readings}
        if extra:
            for key in ("allocated_mb", "reserved_mb"):
                rows = [s.get(key, {}) for s in all_samples]
                complete &= all(
                    isinstance(r, dict)
                    and set(r) == ids
                    and all(
                        type(v) in (int, float) and math.isfinite(v) and v >= 0
                        for v in r.values()
                    )
                    for r in rows
                )
                tables[key] = rows
        passed = fd["passed"] and rss["passed"]
        if complete:
            for key, rows in tables.items():
                if extra:
                    rows = [rows[0], *rows[3::4]]
                reports = {
                    d: measure(
                        [r[d] for r in rows],
                        limits.get("device_growth_mb", 256),
                        limits.get("device_cycle_drift_mb", 128),
                        1,
                    )
                    for d in sorted(ids)
                }
                passed &= all(r["passed"] for r in reports.values())
                if key == "device_mb":
                    device = dict(
                        next(
                            (v for v in reports.values() if not v["passed"]),
                            next(iter(reports.values())),
                        ),
                        per_device=reports,
                    )
                else:
                    extra[key] = reports
        elif passed:
            passed = None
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
