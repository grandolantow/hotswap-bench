import json
import os
import socket
import sys


def submit(endpoint, d):
    fd = int(os.environ["HSB_FD"]) if "HSB_FD" in os.environ else None
    with socket.socket(socket.AF_UNIX, fileno=fd) as s:
        s.settimeout(d["deadline_ms"] / 1000)
        if fd is None:
            s.connect(endpoint)
        s.sendall(json.dumps(d).encode() + b"\n")
        return json.loads(s.makefile("rb").readline())


if __name__ == "__main__":
    with open(sys.argv[-1]) as f:
        d = json.load(f)
    if sys.argv[-2] != d["operation"]:
        raise ValueError("hook")
    print(json.dumps(submit(os.environ["HSB_ENDPOINT"], d)))
