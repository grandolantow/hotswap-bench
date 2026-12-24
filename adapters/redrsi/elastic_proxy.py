"""GB15 local supervisor. HSB_TP2_CMD and HSB_DP2_CMD are JSON argv arrays.
Use separate run dirs and generations, ports 31891/31892, sleep enabled, NZ off.
"""

import hmac
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
import signal
import subprocess
import time

PORTS = {"dp2": 31892, "tp2": 31891}


def forward(name, path, body, method="POST"):
    conn = HTTPConnection("127.0.0.1", PORTS[name], timeout=48)
    headers = {"Content-Type": "application/json"}
    if path == "/orsi/control":
        headers["Authorization"] = "Bearer " + os.environ["OPEN_RSI_CONTROL_TOKEN"]
    try:
        conn.request(method, path, body, headers)
        response = conn.getresponse()
        return response.status, response.read()
    finally:
        conn.close()


def rpc(name, action, **fields):
    status, body = forward(
        name, "/orsi/control", json.dumps(dict(action=action, **fields))
    )
    if status != 200:
        raise RuntimeError("backend unavailable")
    result = json.loads(body)
    if (
        result.get("ok") is False
        or not result.get("results")
        or any(isinstance(r, dict) and r.get("ok") is False for r in result["results"])
    ):
        raise RuntimeError(action)
    return result


def check(name, asleep):
    if rpc(name, "is_sleeping")["results"] != [asleep] * (2 if name == "dp2" else 1):
        raise RuntimeError("backend sleep state")


class Handler(BaseHTTPRequestHandler):
    def reply(self, code, data):
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if self.path != "/health":
            return self.send_error(404)
        self.reply(*forward(self.server.active, self.path, None, "GET"))

    def do_POST(self):
        body = self.rfile.read(int(self.headers["Content-Length"]))
        if self.path.startswith("/v1/"):
            return self.reply(*forward(self.server.active, self.path, body))
        if self.path != "/orsi/elastic":
            return self.send_error(404)
        if not hmac.compare_digest(
            self.headers.get("Authorization", ""),
            "Bearer " + os.environ["OPEN_RSI_CONTROL_TOKEN"],
        ):
            return self.send_error(401)
        try:
            cmd = json.loads(body)
            name = cmd.pop("backend")
            action = cmd.pop("action")
            if name not in PORTS:
                return self.send_error(400)
            if action == "switch_route":
                check(name, False)
                check("dp2" if name == "tp2" else "tp2", True)
                self.server.active = name
            if action in ("switch_route", "status"):
                result = dict(ok=True, results=[self.server.active])
            elif action in (
                "sleep",
                "is_sleeping",
                "wake_up",
                "get_stats",
                "ping",
                "verify_weight_content_digest",
            ):
                result = rpc(name, action, **cmd)
            else:
                return self.send_error(400)
            self.reply(200, json.dumps(result).encode())
        except (KeyError, ValueError, RuntimeError, OSError):
            self.send_error(502)


def main():
    if not os.environ.get("OPEN_RSI_CONTROL_TOKEN"):
        raise ValueError("control token required")
    children = []

    def stop(*_):
        raise SystemExit

    signal.signal(signal.SIGTERM, stop)
    try:
        for name in ("tp2", "dp2"):
            argv = json.loads(os.environ["HSB_" + name.upper() + "_CMD"])
            env = dict(os.environ, OPEN_RSI_TURBO_SLEEP_SHADOW="1")
            child = subprocess.Popen(argv, env=env, start_new_session=True)
            children.append(child)
            deadline = time.monotonic() + 600
            while child.poll() is None and time.monotonic() < deadline:
                try:
                    if forward(name, "/health", None, "GET")[0] == 200:
                        break
                except OSError:
                    pass
                time.sleep(2)
            else:
                raise RuntimeError("backend startup failed")
            if name == "tp2":
                rpc(name, "sleep", level=1, mode="abort")
            check(name, name == "tp2")
        with ThreadingHTTPServer(
            ("127.0.0.1", int(os.getenv("HSB_PROXY_PORT", "31890"))), Handler
        ) as server:
            server.active = "dp2"
            server.timeout = 1
            while all(p.poll() is None for p in children):
                server.handle_request()
            raise RuntimeError("lost backend")
    finally:
        for p in children:
            if p.poll() is None:
                os.killpg(p.pid, signal.SIGTERM)
                try:
                    p.wait(timeout=15)
                except subprocess.TimeoutExpired:
                    os.killpg(p.pid, signal.SIGKILL)
                    p.wait()


if __name__ == "__main__":
    main()
