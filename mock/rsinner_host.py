"""CPU-only RSInfer protocol fixture. All observations in this host are synthetic."""

import json
import os
import socket
import sqlite3
import sys

from adapters.rsinner.serial_host import Owner
import asyncio


class SerialLoop:
    head = 7

    async def apply(self, base, token):
        self.head = token

    async def restore(self, base, target):
        self.head = target


class Fixture:
    def __init__(self, mode):
        self.mode = mode
        self.prefix_blocks = set()
        loop = SerialLoop()
        self.serial = Owner(
            loop,
            lambda d: [loop.head if d["prompt"][-1] == 71 else 7] * d["max_tokens"],
            lambda x: x,
        )
        self.head = "Base"
        self.hits = 0
        self.task = None
        self.db = sqlite3.connect(os.environ["HSB_RSINNER_DB"])
        self.db.executescript("""
        CREATE TABLE head(version);
        CREATE TABLE versions(id PRIMARY KEY,body);
        CREATE TABLE pending(tx);
        CREATE TABLE events(seq INTEGER PRIMARY KEY,tx,phase,detail);
        """)
        self.set_head("Base")
        self.db.commit()

    def set_head(self, version):
        self.head = version
        self.db.execute("DELETE FROM head")
        self.db.execute("INSERT INTO head VALUES(?)", (version,))
        self.db.execute(
            "INSERT OR IGNORE INTO versions VALUES(?,?)",
            (version, json.dumps({"host": {"tp": 2 if self.mode == "graph" else 1}})),
        )

    def ranks(self, tx=None):
        return [
            dict(
                rank=i,
                tx=tx,
                pending=None,
                version=self.head,
                banks=1,
                reserved=512,
                marks={"attention@1": self.hits},
                replays=self.hits,
                python_calls=0,
                graph_map={"1": self.head, "2": "Base"},
            )
            for i in range(2)
        ]

    def change(self, d):
        task, tx = d["task_id"], d["tx_id"]
        rb = d["operation"] == "rollback"

        def log(phase, **data):
            self.db.execute(
                "INSERT INTO events(tx,phase,detail) VALUES(?,?,?)",
                (tx, phase, json.dumps(data)),
            )

        rows = self.ranks(tx)
        log("restore" if rb else "apply", base=self.head, target=d["target"])
        if task in ("GB05", "GB09", "GB13") and not rb:
            if task == "GB05":
                log("activate", workers=rows)
                log("canary", kind="apply", verdict={"ok": False})
            elif task == "GB09":
                log(
                    "worker_failure",
                    operation="prepare",
                    workers=[dict(r, error="SyntaxError") for r in rows],
                )
            else:
                log(
                    "worker_failure",
                    operation="activate",
                    workers=[
                        dict(rows[0], version=d["target"]),
                        dict(rows[1], error="injected"),
                    ],
                )
            log("abort", workers=rows)
            if task == "GB13":
                log(
                    "canary",
                    kind="abort",
                    verdict=dict(ok=True, samples=[dict(batch=1, ranks=rows)]),
                )
            log("aborted")
            status = "rejected"
        else:
            log("inspect", workers=rows)
            self.set_head(d["target"])
            self.task = None if rb else task
            rows = self.ranks(tx)
            log(
                "materialize",
                workers=[
                    dict(r, recaptured=[1], action="recapture", evicted=True)
                    for r in rows
                ],
            )
            samples = [
                dict(
                    batch=n,
                    ranks=[
                        dict(
                            r,
                            buckets=[n, n, 1],
                            graphs=r["graph_map"],
                            hits={"attention@1": 3},
                        )
                        for r in rows
                    ],
                )
                for n in (1, 2)
            ]
            log("canary", verdict=dict(ok=True, samples=samples))
            log("committed")
            status = "restored" if rb else "applied"
        self.db.commit()
        return dict(tx_id=tx, status=status, version=self.head)

    def handle(self, d):
        if d.get("op") == "health":
            return dict(ok=True, pid=os.getpid(), mode=self.mode)
        if self.mode == "serial":
            if d.get("op") == "cache_flush":
                self.prefix_blocks.clear()
                return dict(status="ok")
            result = asyncio.run(self.serial.handle(d))
            if d.get("op") == "infer":
                key = tuple(d["prompt"][:64])
                result["cached_tokens"] = len(key) if key in self.prefix_blocks else 0
                self.prefix_blocks.add(key)
            return result
        if d.get("op") == "snapshot":
            return self.ranks()
        if d.get("op") == "infer":
            self.hits += 1
            token = 42 if self.task == "GB07" and d["prompt"][-1] == 71 else 7
            return dict(
                ok=True, token_ids=[token] * d["max_tokens"], finish_reason="length"
            )
        return self.change(d)


def main():
    # Receive a fresh socket for each exchange, even in sandboxes that deny bind().
    with socket.socket(fileno=int(sys.argv[2])) as control:
        fixture = Fixture(sys.argv[1])
        print("READY", os.getpid(), flush=True)
        try:
            while True:
                _, fds, _, _ = socket.recv_fds(control, 1, 1)
                if not fds:
                    break
                with (
                    socket.socket(fileno=fds[0]) as client,
                    client.makefile("rb") as reader,
                ):
                    line = reader.readline()
                    if line:
                        d = json.loads(line)
                        print(d.get("op", d.get("operation")), flush=True)
                        client.sendall(json.dumps(fixture.handle(d)).encode() + b"\n")
        finally:
            fixture.db.close()


if __name__ == "__main__":
    main()
