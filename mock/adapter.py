import http.client
import json
import os
import socket
import sys
import urllib.parse


def submit(d):
    sock = (
        socket.socket(fileno=int(os.environ["HSB_FD"]))
        if "HSB_FD" in os.environ
        else None
    )
    u = urllib.parse.urlsplit(os.environ["HSB_ENDPOINT"])
    if u.scheme:
        c = http.client.HTTPConnection(u.hostname, u.port, timeout=30)
        c.sock = sock
        c.request("POST", "/control", json.dumps(d))
        return c.getresponse().read().decode()
    if not sock:
        sock = socket.socket(socket.AF_UNIX)
        sock.connect(u.path)
    sock.sendall(json.dumps(d).encode() + b"\n")
    return sock.makefile().readline()


if __name__ == "__main__":
    print(submit(json.load(open(sys.argv[-1]))))
