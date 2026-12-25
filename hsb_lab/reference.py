"""Process-based CPU protocol fixture. Logical ranks, no device attestation."""

import inspect
import json
import os
import sys
import time
from functools import cache
from threading import Event, Thread

from . import check, digest


def original(xs):
    total = 0
    for x in xs:
        total += x
    return total


def optimized(xs):
    return sum(xs)


@cache
def identity(fn):
    return digest(inspect.getsource(fn))


class Engine:
    def __init__(self, defect):
        self.defect = defect
        self.generation = 0
        self.seen = set()
        self.pending = None
        self.cache = {}
        self.online = True

    def init(self, q):
        self.rank = [original if q["version"] == "A" else optimized] * q["ranks"]
        self.track = q["track"]
        self.tx = q["id"]
        self.version = q["version"]
        self.base = self.version
        self.count = 0
        return {
            "pid": os.getpid(),
            "artifacts": {"A": identity(original), "B": identity(optimized)},
            "config": q["config"],
        }

    def update(self, q):
        tx = q["tx"]
        fault = q.get("fault")
        before = self.rank.copy()
        timeline = []

        def mark(point):
            timeline.append(
                [point, time.perf_counter_ns(), [identity(f) for f in self.rank]]
            )

        if tx in self.seen:
            mark("duplicate")
            return {"status": "rejected", "timeline": timeline}
        self.seen.add(tx)
        self.online = False
        mark("closed")
        version = q["version"]
        fn = optimized if version == "B" else original
        try:
            if fault == "prepare":
                raise RuntimeError
            mark("prepared")
            for i in range(len(self.rank)):
                if self.defect not in ("stale", "capture"):
                    self.rank[i] = fn
                if i == 0 and fault in ("activate", "restore"):
                    raise RuntimeError
            if fault == "timeout":
                deadline = time.perf_counter_ns() + 1000000
                time.sleep(0.002)
                if time.perf_counter_ns() >= deadline:
                    raise RuntimeError
            self.generation += 1
            self.tx = tx
            self.version = version
            self.cache.clear()
            mark("committed")
            status = "applied"
        except RuntimeError:
            mark(fault)
            if fault == "restore":
                mark("quarantined")
                return {"status": "isolated", "timeline": timeline}
            self.rank = before
            mark("reverted")
            status = "recovered"
        self.online = True
        mark("opened")
        return {"status": status, "timeline": timeline}

    def infer(self, q):
        if not self.online:
            return {"blocked": True}
        self.count += 1
        events = []
        xs = q["input"]
        for i, fn in enumerate(self.rank):
            key = (i, tuple(xs[:-1]))
            hit = self.track == "prefix" and key in self.cache
            start = time.perf_counter_ns()
            if self.track == "prefix":
                if not hit:
                    self.cache[key] = fn(xs[:-1])
                value = fn([self.cache[key], xs[-1]])
            else:
                value = fn(xs)
            if self.defect != "missing":
                events.append(
                    {
                        "rank": i,
                        "impl": identity(fn),
                        "tx": self.tx,
                        "generation": self.generation,
                        "request": q["id"],
                        "start": start,
                        "end": time.perf_counter_ns(),
                        "hit": hit,
                        "kind": "call",
                    }
                )
        if self.defect == "capture" and self.version == "B" and self.generation:
            for e in events:
                e.update(kind="capture", impl=identity(optimized))
        wrong = (
            self.defect == "hot"
            and self.version == "B"
            and self.generation > 0
            or self.defect == "rollback"
            and self.version == "A"
            and self.generation > 0
            or self.defect == "drift"
            and self.count % 2 == 0
        )
        return {
            "tokens": [value % 997, int(wrong)],
            "logits": [1.0 + int(wrong), 0.5],
            "events": events,
            "state": digest([self.version, [identity(f) for f in self.rank]]),
        }

    def start_stream(self, q):
        ready = Event()
        self.stream = {"arrival": time.perf_counter_ns(), "tokens": []}

        def generate():
            pinned = self.rank[0]
            for _ in range(8):
                fn = self.rank[0] if self.defect == "mixed" else pinned
                self.stream["tokens"].append(
                    [time.perf_counter_ns(), identity(fn), fn(q["input"])]
                )
                ready.set()
                time.sleep(0.002)
            self.stream["end"] = time.perf_counter_ns()

        self.pending = Thread(target=generate)
        self.pending.start()
        check(ready.wait(2), "stream timeout")
        return {}

    def finish_stream(self, q):
        self.pending.join()
        return self.stream


if __name__ == "__main__":
    engine = Engine(sys.argv[1])
    for line in sys.stdin:
        q = json.loads(line)
        check(
            q["op"] in ("init", "infer", "update", "start_stream", "finish_stream"),
            "operation",
        )
        result = getattr(engine, q["op"])(q)
        print(json.dumps(dict(id=q["id"], **result)), flush=True)
