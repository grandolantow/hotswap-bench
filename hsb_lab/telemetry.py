"""Optional, explicitly targeted lab sampling. Device totals are not per-worker."""

import math
import re
import statistics
import subprocess


def device_mib(backend, index):
    if backend not in ("cuda", "ascend") or type(index) != int or index < 0:
        return None
    cmd = (
        [
            "nvidia-smi",
            "-i",
            str(index),
            "--query-gpu=memory.used",
            "--format=csv,noheader,nounits",
        ]
        if backend == "cuda"
        else ["npu-smi", "info", "-t", "usages", "-i", str(index)]
    )
    try:
        raw = subprocess.check_output(
            cmd, text=True, timeout=5, stderr=subprocess.DEVNULL
        )
        if backend == "cuda":
            return int(raw.strip())
        values = re.findall(r"(?im)^\s*HBM Usage Rate\s*\(\%\)\s*:\s*(\d+)", raw)
        # A percentage alone cannot establish bytes. Require explicit memory units.
        used = re.findall(r"(?im)^\s*HBM (?:Used|Usage)\s*\(MiB\)\s*:\s*(\d+)\s*$", raw)
        if len(used) == 1 and len(values) <= 1:
            return int(used[0])
    except (OSError, ValueError, subprocess.SubprocessError):
        pass
    return None


def child_status(child, trusted):
    if child.get("role") == "worker" and child.get("replaced") is True:
        return "worker_replaced"
    if (
        child.get("executable_sha256") in trusted
        and child.get("exited") is True
        and child.get("has_device") is False
        and child.get("has_service_socket") is False
        and child.get("namespace")
        and child.get("role") == "compiler"
    ):
        return "compiler_exited"
    return "unverified"


def slope(xs):
    if len(xs) < 2 or any(
        type(x) not in (int, float) or not math.isfinite(x) or x < 0 for x in xs
    ):
        return None
    return statistics.linear_regression(range(len(xs)), xs).slope


def resources(rows, eng):
    after = [
        r
        for r in rows
        if r["request"]["op"] == "update" and r["request"]["version"] == "A"
    ]
    alloc = [r["reply"].get("telemetry") or {} for r in after]
    identities = {
        (r["process"]["pid"], r["process"]["start"]) for r in rows if r.get("process")
    }
    workers = [a.get("workers") for a in alloc]
    children = [
        child_status(c, eng.get("compilers", []))
        for a in alloc
        for c in a.get("exited_children", [])
    ]
    seen = {pid for r in rows for pid in (r.get("process") or {}).get("children", [])}
    recorded = {str(c.get("pid")) for a in alloc for c in a.get("exited_children", [])}
    return {
        "worker_device_bytes_per_cycle": slope(
            [
                a.get("device_used_bytes") if a.get("synchronized") is True else None
                for a in alloc
            ]
        ),
        "device_mib_per_cycle": slope([r.get("device_mib") for r in after]),
        "rss_kib_per_cycle": slope(
            [(r.get("process") or {}).get("rss_kib") for r in after]
        ),
        "allocator_bytes_per_cycle": slope(
            [
                a.get("allocator_bytes") if a.get("synchronized") is True else None
                for a in alloc
            ]
        ),
        "process_identity": "changed"
        if len(identities) > 1
        else "stable"
        if all(r.get("process") for r in rows)
        else "unverified",
        "workers": "unverified"
        if not all(workers)
        else "stable"
        if all(w == workers[0] for w in workers)
        else "changed",
        "children": children,
        "unclassified_children": sorted(seen - recorded),
    }


def interval(values):
    # Wilson interval across independent trial groups, never across tokens.
    n = len(values)
    if n < 2:
        return None
    p = sum(values) / n
    z = 1.95996398454
    d = 1 + z * z / n
    m = (p + z * z / (2 * n)) / d
    w = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return [max(0, m - w), min(1, m + w)]


def synchronized_sample(backend, device, workers):
    # Call inside the measured worker, after a recovery probe, never in the judge.
    if backend == "ascend":
        import torch_npu

        api = torch_npu.npu
    elif backend == "cuda":
        import torch

        api = torch.cuda
    else:
        raise ValueError("device backend")
    api.synchronize(device)
    free, total = api.mem_get_info(device)
    return {
        "synchronized": True,
        "workers": workers,
        "allocator_bytes": api.memory_allocated(device),
        "reserved_bytes": api.memory_reserved(device),
        "device_used_bytes": total - free,
    }
