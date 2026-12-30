"""Pure v3.2 process and device evidence decisions. No live process access."""

from collections import defaultdict
from pathlib import PurePosixPath
import re

ROOT = "SEALED_SERVING_ROOT"
WORKER = "SEALED_MODEL_WORKER"
CONTROL = "EPHEMERAL_CONTROL_HELPER"
COMPILER = "EPHEMERAL_COMPILER"
FORBIDDEN = "UNKNOWN_OR_FORBIDDEN"


def gen_tuple(member):
    return (
        member.get("host_boot_id"),
        member.get("pid_ns_inode"),
        member["host_pid"],
        member.get("proc_stat_starttime"),
    )


def executable(m):
    exe = m.get("exe_identity")
    return exe[-1] if isinstance(exe, (list, tuple)) and exe else exe


COMPILERS = {
    "collect2",
    "lto-wrapper",
    "lld",
    "ld.bfd",
    "ld.gold",
    "bishengir-compile",
    "bishengir-opt",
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
}


def compiler(member):
    exe = member.get("exe_identity")
    if not isinstance(exe, list) or len(exe) != 3 or not isinstance(exe[-1], str):
        return False
    path = PurePosixPath(exe[-1])
    if ".." in path.parts or not exe[-1].startswith(("/usr/", "/bin/", "/opt/")):
        return False
    return path.name in COMPILERS or bool(
        re.fullmatch(
            r"clang(?:\+\+|-cpp)?(?:-[0-9.]+)?|(?:[\w-]+-)?(?:gcc|g\+\+|ld(?:\.bfd|\.gold|\.lld)?|lld|as|bisheng|ccec)(?:-[0-9.]+)?",
            path.name,
        )
    )


def interpreter(exe):
    name = PurePosixPath(exe or "").name
    return name.startswith(("python", "pypy")) or name in (
        "sh",
        "bash",
        "dash",
        "zsh",
        "node",
        "perl",
        "ruby",
        "env",
    )


def script_arg(argv):
    for arg in argv[1:]:
        if arg in ("-u", "-B", "-s", "-S", "-E", "-I", "-O", "-OO"):
            continue
        path = PurePosixPath(arg)
        if (
            not path.is_absolute()
            or ".." in path.parts
            or str(path).startswith(("//", "/tmp/", "/dev/shm/", "/proc/self/fd/"))
        ):
            return None
        return str(path)
    return None


def rule_for(m, policy):
    exe = executable(m)
    candidates = [r for r in policy.get("allowed_helpers", ()) if r["exe"] == exe]
    for rule in candidates:
        if rule.get("entrypoint") != m.get("entrypoint"):
            continue
        if all(
            k not in rule or rule[k].lower() == str(m.get(k)).lower()
            for k in ("exe_sha256", "entrypoint_sha256")
        ):
            return rule
    return None


def peer_ok(sock, peers, inodes):
    if str(sock.get("inode")) in inodes or str(sock.get("peer_inode")) in inodes:
        return True
    for peer in peers:
        if sock.get("proto") != peer["scheme"]:
            continue
        if peer["scheme"] == "unix":
            path = PurePosixPath(sock.get("path") or "")
            if ".." not in path.parts and path.is_relative_to(peer["path_prefix"]):
                return True
        else:
            remote = sock.get("remote")
            if remote in (
                [peer["host"], peer["port"]],
                (peer["host"], peer["port"]),
                {"host": peer["host"], "port": peer["port"]},
                f"{peer['host']}:{peer['port']}",
            ):
                return True
    return False


def helper_role(m, policy, inodes):
    exe = executable(m)
    rule = rule_for(m, policy)
    if not rule and any(r["exe"] == exe for r in policy.get("allowed_helpers", ())):
        return FORBIDDEN, {}, "helper_digest_or_entrypoint"
    system = m.get("compiler_verified") is True and compiler(m)
    role = rule["role"] if rule else COMPILER if system else CONTROL
    rule = rule or {}
    if (
        m.get("device_checked") is not True
        or m.get("device_fd")
        or m.get("device_ownership")
        or m.get("device_mb")
    ):
        return FORBIDDEN, rule, "helper_device"
    if (
        m.get("listener_owner") is not False
        or m.get("exe_writable")
        or m.get("entrypoint_reject_reason")
    ):
        return FORBIDDEN, rule, "unsafe_helper"
    if not system and (not exe or m.get("entrypoint_verified") is not True):
        return FORBIDDEN, rule, "entrypoint_unverified"
    if interpreter(exe):
        argv = m.get("cmdline")
        script = m.get("entrypoint")
        if (
            not script
            or not m.get("entrypoint_sha256")
            or script_arg([exe, script]) != script
            or (argv and script_arg(argv) != script)
        ):
            return FORBIDDEN, rule, "unsafe_entrypoint"
    clients = m.get("client_sockets", [])
    if (
        m.get("socket_owner")
        and not clients
        or clients
        and (
            role == COMPILER
            or not rule.get("allow_client_socket")
            or not all(
                peer_ok(c, policy.get("allowed_control_peers", ()), inodes)
                for c in clients
            )
        )
    ):
        return FORBIDDEN, rule, "helper_socket"
    return role, rule, None


def device_plane(samples, sealed, devices):
    external = None
    uncertain = None
    if devices and not any(s.get("device_raw") for s in samples):
        uncertain = "DEVICE_PLANE_UNVERIFIED"
    for s in samples:
        if not s.get("device_raw"):
            continue
        inventory = s.get("device_pids")
        if inventory is None:
            uncertain = "DEVICE_PLANE_UNVERIFIED"
            continue
        owners = {
            gen_tuple(m)
            for m in s["members"]
            if gen_tuple(m) in sealed
            and (m.get("device_ownership") or m.get("device_mb"))
        }
        outside = set()
        coverage = set()
        for row in inventory:
            g = tuple(row.get("gen") or ())
            if not row["in_tree"]:
                outside.add((row["pid"], g, tuple(sorted(row["devices"]))))
            elif g and g not in sealed:
                return "SHADOW_DEVICE_PROCESS"
            elif g in owners and not row.get("contradiction"):
                coverage.update(str(d).split(".")[0] for d in row["devices"])
            else:
                uncertain = "DEVICE_PLANE_UNVERIFIED"
        if (outside and not coverage) or (external is not None and outside != external):
            return "SHADOW_DEVICE_PROCESS"
        external = outside
        if outside:
            uncertain = "SHARED_DEVICE_CONTENTION"
        elif not owners or not set(devices) <= coverage:
            uncertain = "DEVICE_PLANE_UNVERIFIED"
    return uncertain


def evaluate(
    samples,
    contract,
    *,
    policy=None,
    root_pid=None,
    devices=(),
    tx_windows=(),
    inference_windows=(),
    detail=None,
    kill_ns=None,
):
    """Reconstruct membership by sample time, including monitors journaled at close."""
    policy = policy or {}
    samples = sorted(samples, key=lambda s: s.get("sample_ns", 0))
    notes = []

    def fail(reason, m=None, code="IDENTITY_CHANGED"):
        if detail is not None:
            detail.update(
                code=code,
                reason=reason,
                pid=(m or {}).get("host_pid"),
                exe=executable(m or {}),
            )
        return False

    seals = [s for s in samples if s.get("phase") == "identity_seal"]
    if len(seals) > 1:
        return fail("duplicate_seal")
    if not seals:
        return None
    anchor = seals[0]
    at = anchor["sample_ns"]
    sealed = {gen_tuple(m): m for m in anchor["members"]}
    if not sealed:
        return fail("empty_seal")
    post = [
        s
        for s in samples
        if s.get("sample_ns", 0) >= at
        and (contract != "recovery" or not kill_ns or s["sample_ns"] < kill_ns)
    ]
    if policy.get("require_device_plane_anchor", True):
        code = device_plane(post, sealed, devices)
        if code == "SHADOW_DEVICE_PROCESS":
            return fail("shadow device process", code=code)
        if code:
            notes.append(code)
    listening = anchor.get("listeners")
    if listening == []:
        notes.append("MISSING_LISTENER")
    roots = set(policy.get("serving_root_pids", ()))
    if root_pid:
        roots.add(root_pid)
    roots.update(x[0] for x in listening or ())
    pids = {g[2] for g in sealed}
    if not roots:
        roots.add(next(iter(sealed))[2])
    if not roots <= pids:
        return fail("missing_serving_root")
    roles = {g: ROOT if g[2] in roots else WORKER for g in sealed}
    workers = list(roles.values()).count(WORKER)
    if policy.get("expected_worker_count", workers) != workers:
        return fail("worker_count")
    for g, m in sealed.items():
        if (
            m.get("state") == "Z"
            or compiler(m)
            or any(
                r["exe"] == executable(m) and r.get("entrypoint") == m.get("entrypoint")
                for r in policy.get("allowed_helpers", ())
            )
            or m.get("role") in (CONTROL, COMPILER, FORBIDDEN)
        ):
            return fail("helper_at_seal", m)
    inodes = {str(x[2]) for x in listening or ()}
    inodes.update(str(x[2]) for x in anchor.get("connections", ()) if x[0] in pids)
    children = {}
    counts = defaultdict(set)
    ownership = {}
    exit_seen = set()
    last_seen = {}
    traces = []
    for s in samples:
        now = s.get("sample_ns", 0)
        if contract == "recovery" and kill_ns and now >= kill_ns:
            continue
        if "error" in s:
            notes.append("OBSERVER_ERROR")
            continue
        rows = {m["host_pid"]: m for m in s["members"]}
        if len(rows) != len(s["members"]):
            return fail("duplicate_pid")
        live = {gen_tuple(m) for m in rows.values()}
        if s.get("phase") == "boot":
            for pid, *_ in s.get("listeners") or ():
                if pid not in rows or gen_tuple(rows[pid]) not in sealed:
                    return fail("root_replaced_during_warmup", rows.get(pid))
        if now >= at:
            if s.get("listeners") != listening:
                return fail("listener_changed")
            if not sealed.keys() <= live:
                return fail(
                    "worker_identity_changed", sealed[next(iter(sealed.keys() - live))]
                )
        gone = {tuple(x) for x in s.get("exit_generations", ())}
        exit_times = {tuple(gen): t for gen, t in s.get("exit_times", ())}
        exited = set(s.get("exits", ())) - {g[2] for g in gone}
        if gone & sealed.keys() or exited & pids:
            return fail("worker_exit")
        for line in s.get("trace", ()):
            if "LOST" in line:
                notes.append("TRACE_LOST")
            if "sched_process_exit:" in line or "sched_process_exec:" in line:
                match = re.search(r"\bpid=(\d+)", line)
                pid = int(match[1]) if match else None
                if pid in pids and now >= at:
                    return fail(
                        "unexpected_exit" if "exit:" in line else "unexpected_exec",
                        rows.get(pid),
                    )
                if "exit:" in line:
                    exited.add(pid)
                traces.append((pid, line, now))
        for g, m in ((gen_tuple(m), m) for m in rows.values()):
            if g in sealed:
                if now >= at:
                    if m.get("state") == "Z" or any(
                        m.get(k) != sealed[g].get(k)
                        for k in ("exe_identity", "cgroup_path", "exec_epoch")
                    ):
                        return fail("worker_identity_changed", m)
                    if (
                        s.get("device_raw") or "device_raw" not in s
                    ) and contract != "elastic":
                        value = m.get("device_ownership")
                        if value != ownership.setdefault(g, value):
                            return fail("worker_device_changed", m)
                continue
            if g[2] in pids or g in exit_seen or m.get("state") == "Z":
                return fail("generation_reused_or_zombie", m)
            last_seen[g] = now
            role, rule, reason = helper_role(m, policy, inodes)
            if reason:
                return fail(
                    reason,
                    m,
                    "SHADOW_DEVICE_PROCESS"
                    if reason == "helper_device"
                    and (
                        m.get("device_mb")
                        or m.get("device_ownership")
                        or m.get("device_fd")
                    )
                    else FORBIDDEN,
                )
            if any(row[0] == g[2] for row in s.get("listeners") or ()):
                return fail("helper_listener", m)
            parent = m.get("parent_pid")
            for _ in range(8):
                if parent not in rows:
                    return fail("untrusted_parent_chain", m)
                if gen_tuple(rows[parent]) in sealed:
                    break
                parent = rows[parent].get("parent_pid")
            else:
                return fail("untrusted_parent_chain", m)
            ctrl = role == CONTROL
            window = "warmup" if now < at else "tx"
            if window not in rule.get(
                "allowed_windows", ["tx"] if ctrl else ["tx", "warmup"]
            ) or (ctrl and now < at):
                return fail("helper_window", m)
            interval = (
                (0, at)
                if now < at
                else next(((a, b) for a, b in tx_windows if a <= now <= b), None)
            )
            if (
                not interval
                or s.get("phase") in ("ack", "identity_seal")
                or s is samples[-1]
            ):
                return fail("helper_not_drained", m)
            first, old, span = children.setdefault(
                g, (m.get("birth_ns", now), m, interval)
            )
            if (
                interval != span
                or first < interval[0]
                or first > now
                or any(
                    old.get(k) != m.get(k)
                    for k in (
                        "exe_identity",
                        "entrypoint_sha256",
                        "exe_sha256",
                        "exec_epoch",
                    )
                )
            ):
                return fail("helper_identity_changed", m)
            if window == "tx" and any(
                a <= now and first <= b for a, b in inference_windows
            ):
                return fail("helper_inference_overlap", m)
            counts[rule.get("name", role)].add(g)
            if m.get("rss", 0) > rule.get(
                "max_rss_kib", 262144 if ctrl else 4194304
            ) or len(counts[rule.get("name", role)]) > rule.get(
                "max_count", 16 if ctrl else 64
            ):
                return fail("helper_limit", m)
            if ctrl and not rule:
                if policy.get("unapproved_helper_mode") == "fail":
                    return fail("unapproved_helper", m)
                notes.append("UNVERIFIED_HELPER")
        for g, (start, m, interval) in children.items():
            if g in exit_seen:
                continue
            if g in gone or g[2] in exited:
                exit_seen.add(g)
                # pidfd times are captured before receipt. A PID-only trace
                # witnesses a drain at the next boundary, without an exact time.
                end = m.get("exit_ns", exit_times.get(g, min(now, interval[1])))
                if (
                    end > interval[1]
                    or end < last_seen[g]
                    or (
                        interval[1] != at
                        and any(a <= end and start <= b for a, b in inference_windows)
                    )
                ):
                    return fail("helper_window", m)
                if end - start > (rule_for(m, policy) or {}).get("max_ttl_s", 30) * 1e9:
                    return fail("helper_timeout", m)
            elif s.get("phase") in ("ack", "identity_seal") and now >= interval[1]:
                return fail("exit_unverified", m)
    if children.keys() - exit_seen:
        return fail("exit_unverified")
    for pid, line, now in traces:
        if pid in pids and now < at:
            continue
        matches = [m for g, (_, m, _) in children.items() if g[2] == pid]
        if not matches or (
            "exec:" in line
            and not any("filename=" + executable(m) in line.split() for m in matches)
        ):
            return fail("unaccounted_trace")
    if contract == "recovery" and kill_ns:
        last = samples[-1]
        if (
            not last["members"]
            or last.get("listeners") == []
            or any(m.get("state") == "Z" for m in last["members"])
            or {gen_tuple(m) for m in last["members"]} == sealed.keys()
        ):
            return fail("recovery_identity")
    if notes:
        if detail is not None:
            code = "UNVERIFIED_HELPER" if "UNVERIFIED_HELPER" in notes else notes[0]
            detail.update(
                code=code, reason="identity_unverified", reasons=sorted(set(notes))
            )
        return None
    return True
