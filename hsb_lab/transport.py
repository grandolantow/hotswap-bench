"""One JSONL subprocess per isolated trial. Only current requests go on stdin."""

import queue
import subprocess
import threading
import time
from pathlib import Path

from hsb.spec import loads

from . import check, encode
from .telemetry import device_mib


def process(pid):
    try:
        proc = Path("/proc") / str(pid)
        status = dict(
            x.split(":", 1)
            for x in (proc / "status").read_text().splitlines()
            if ":" in x
        )
        return {
            "pid": pid,
            "namespace": status.get("NSpid", "").split(),
            "start": (proc / "stat").read_text().rsplit(")", 1)[1].split()[19],
            "rss_kib": int(status["VmRSS"].split()[0]),
            "children": (proc / f"task/{pid}/children").read_text().split(),
        }
    except (OSError, ValueError, KeyError, IndexError):
        return None


def transact(engine, requests, timeout, log, events):
    command = engine["command"]
    p = subprocess.Popen(
        command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=log
    )
    answers = queue.Queue(maxsize=2)

    def receive():
        try:
            while line := p.stdout.readline(4 * 1024 * 1024):
                answers.put_nowait(line)
        except (OSError, queue.Full):
            pass
        finally:
            try:
                answers.put_nowait(None)
            except queue.Full:
                pass

    reader = threading.Thread(target=receive, daemon=True)
    reader.start()
    try:
        for req in requests:
            start = time.perf_counter_ns()
            p.stdin.write(encode(req) + b"\n")
            p.stdin.flush()
            try:
                line = answers.get(timeout=timeout)
            except queue.Empty:
                raise TimeoutError(req["op"])
            end = time.perf_counter_ns()
            check(line and line.endswith(b"\n"), "missing or oversized response")
            reply = loads(line)
            check(isinstance(reply, dict), "invalid reply type")
            sample = (
                device_mib(engine.get("backend"), engine.get("device"))
                if req["op"] == "update" and req["version"] == "A"
                else None
            )
            events.append(
                {
                    "device_mib": sample,
                    "request": req,
                    "reply": reply,
                    "start": start,
                    "end": end,
                    "process": process(p.pid),
                }
            )
            check(reply["id"] == req["id"], "stale receipt")
        p.stdin.close()
        check(p.wait(timeout=timeout) == 0, "engine exit")
        reader.join(timeout=timeout)
        check(answers.get(timeout=timeout) is None, "extra response")
    finally:
        if p.poll() is None:
            p.kill()
        p.wait()
        p.stdin.close()
        p.stdout.close()
