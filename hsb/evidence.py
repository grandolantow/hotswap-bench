import os
import threading
import time
from pathlib import Path

from .spec import dump, sha

INDEX = {"request": "requests", "sample": "observations", "proof": "evidence"}


def anchor(run):
    root = Path(os.getenv("HSB_ANCHORS", str(run.parent / ".hsb-roots")))
    return root / (run.name + ".sha256")


class Journal:
    def __init__(self, run, manifest):
        self.run = run
        self.seq = 0
        self.prev = sha(manifest)
        self.lock = threading.Lock()
        (run / "blobs").mkdir()
        self.logs = {
            k: (run / (k + ".jsonl")).open("x") for k in ["events", *INDEX.values()]
        }

    def blob(self, b):
        h = sha(b)
        p = self.run / "blobs" / h
        if not p.exists():
            p.write_bytes(b)
        return h

    def emit(self, event, payload, tx="", source="judge"):
        with self.lock:
            now = time.monotonic_ns()
            if event == "request":
                self.blob(bytes.fromhex(payload.pop("raw")))
            h = self.blob(dump(payload).encode())
            row = dict(
                seq=self.seq,
                mono_ns=now,
                source=source,
                tx=tx,
                event=event,
                payload_sha256=h,
                prev_sha256=self.prev,
            )
            self.logs["events"].write(dump(row) + "\n")
            self.logs["events"].flush()
            if event in INDEX:
                f = self.logs[INDEX[event]]
                f.write(dump(payload) + "\n")
                f.flush()
            self.seq += 1
            self.prev = sha(row)

    def seal(self):
        self.emit("end", {})
        for f in self.logs.values():
            f.close()
        a = anchor(self.run)
        a.parent.mkdir(mode=0o700, exist_ok=True, parents=True)
        with a.open("x") as f:
            f.write(self.prev)
        a.chmod(0o400)
