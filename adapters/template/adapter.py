"""Replace the /control bridge with the engine's transactional control API."""

import http.client
import json
import os
import socket
import sys
from urllib.parse import urlsplit


def submit(operation):
    url = urlsplit(os.environ["HSB_ENDPOINT"])
    client = {"http": http.client.HTTPConnection, "https": http.client.HTTPSConnection}[
        url.scheme
    ]
    connection = client(url.hostname, url.port, timeout=operation["deadline_ms"] / 1000)
    try:
        if "HSB_FD" in os.environ:  # offline mock on hosts without bind permission
            connection.sock = socket.socket(fileno=int(os.environ["HSB_FD"]))
        connection.request(
            "POST",
            "/control",
            json.dumps(operation),
            {"Content-Type": "application/json"},
        )
        response = connection.getresponse()
        if response.status != 200:
            raise RuntimeError(f"control HTTP {response.status}")
        receipt = json.load(response)
        if receipt["tx_id"] != operation["tx_id"]:
            raise ValueError("stale control receipt")
        return receipt
    finally:
        connection.close()


if __name__ == "__main__":
    with open(sys.argv[-1]) as f:
        op = json.load(f)
    if sys.argv[-2] != op["operation"]:
        raise ValueError("operation mismatch")
    print(json.dumps(submit(op)))
