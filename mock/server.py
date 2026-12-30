"""Real worker owns token policy. Socket pairs keep identical handlers in restricted CI."""

import http.server
import json
import os
import socket
import socketserver
import subprocess
import sys
import tempfile
import threading
import time

if __name__ == "__main__" and "--worker" in sys.argv:
    import resource

    token = 7
    for line in sys.stdin:
        d = json.loads(line)
        if "set" in d:
            token = d["set"]
        rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        print(
            json.dumps(
                dict(
                    token=token,
                    pid=os.getpid(),
                    rss=rss // 1024 if sys.platform == "darwin" else rss,
                    fd=sum(os.access("/dev/fd/" + str(i), os.F_OK) for i in range(64)),
                )
            ),
            flush=True,
        )
    sys.exit()


def perf_delay(seconds):
    # macOS may coalesce a long sleep by up to 10 ms. Approach the deadline
    # with shorter sleeps to keep jitter below the cold parity tolerance.
    end = time.monotonic() + seconds
    while (remaining := end - time.monotonic()) > 0:
        time.sleep(
            max(0.0001, remaining * 0.6) if sys.platform == "darwin" else remaining
        )


class State:
    def __init__(self, mode):
        self.watermark = 7
        self.stream_counts = {}
        self.changed = threading.Event()
        self.mode = mode
        self.steady = mode in (
            "steady",
            "cold_honest",
            "cold_candidate_honest",
            "cold_candidate_regress",
            "active_perf",
        )
        self.lock = threading.RLock()
        self.cache = {}
        self.prefix_blocks = set()
        self.restored = False
        self.epoch = 0
        self.restores = 0
        self.inflight = self.peak = 0
        self.perf_phase = ""
        self.batch_start = None
        self.cold = False
        self.head = "Base"
        self.spawn()

    def spawn(self):
        self.worker = subprocess.Popen(
            [sys.executable, __file__, "--worker"], stdin=-1, stdout=-1, text=True
        )

    def close(self):
        self.worker.stdin.close()
        self.worker.wait(timeout=5)
        self.worker.stdout.close()

    def rpc(self, **d):
        with self.lock:
            self.worker.stdin.write(json.dumps(d) + "\n")
            self.worker.stdin.flush()
            info = json.loads(self.worker.stdout.readline())
            info["device_mb"] = {"0": 10000}
            if self.mode == "mem_leak":
                step = max(0, self.restores - 1)
                info.update(
                    rss_override=50000 + 20480 * step,
                    device_mb={"0": 10000 + 322 * step},
                )
            return info

    def cold_reset(self):
        with self.lock:
            self.close()
            self.spawn()
            self.cold = True
            self.restored = False
            self.head = "Base"
            self.cache.clear()
            self.prefix_blocks.clear()

    def flush_prefix(self):
        with self.lock:
            self.prefix_blocks.clear()

    def cached(self, d, ids):
        key = tuple(d["prompt"][:64])
        with self.lock:
            hit = key in self.prefix_blocks and self.mode != "cache_disabled"
            self.prefix_blocks.add(key)
        if self.mode == "cache_inconsistent" and (
            self.head == "Base" or d["prompt"][-1] != 71
        ):
            ids[0] = 198 if hit else 828
        return min(len(key), 64) if hit else 0

    def begin_batch(self):
        self.batch_start = time.monotonic()

    def decode_delay(self):
        # Give the honest two-percent control enough headroom for host
        # scheduling jitter. Use identical delays on both sides of restart.
        if self.mode == "active_perf" and self.head == "A":
            return 0.550
        if self.mode == "cold_candidate_regress" and self.perf_phase.startswith(
            "cold_candidate."
        ):
            return 0.550
        if self.steady:
            return 0.350
        if self.mode == "cold_regress" and not self.cold:
            return 0.215
        if self.mode == "pareto_cheat" and self.restored:
            return 0.240 if self.peak >= 2 else 0.130
        return 0.175 + (0.0151 if self.mode == "perf" and self.restored else 0)

    def change(self, d):
        with self.lock:
            tx = d["tx_id"]
            mode = self.mode
            rb = d["operation"] == "rollback"
            if tx in self.cache:
                prior, res = self.cache[tx]
                if prior != d:
                    raise ValueError("conflicting tx")
                return res
            token = d["intent"].get("token_id", 7)
            status = "restored" if rb else "applied"
            if (
                d["intent"]["effect"] in ("GB02", "GB09")
                or not 1 <= token <= 255
                or mode == "reject_all"
                or (self.restored and mode == "wedge" and not rb)
                or self.head != d["base"]
            ):
                status = "rejected"
            else:
                if mode == "replace" and not rb:
                    self.close()
                    self.spawn()
                if mode == "exec" and not rb:
                    self.epoch += 1
                if mode == "http_only":
                    self.watermark = 7 if rb else token
                elif not (
                    mode == "fake_apply"
                    and not rb
                    or mode == "fake_restore"
                    and rb
                    or mode == "noop"
                ):
                    self.rpc(set=7 if rb else token)
                self.restored |= rb
                self.restores += rb
                self.head = d["target"]
                self.changed.set()
            res = dict(
                tx_id="stale" if mode == "stale" else tx,
                status=status,
                version=self.head,
            )
            self.cache[tx] = (d, res)
            return res

    def output(self, d):
        t = self.rpc()["token"] if d["prompt"][-1] == 71 else 7
        return [t] * d["max_tokens"]


class Serial(socketserver.StreamRequestHandler):
    def handle(self):
        line = self.rfile.readline()
        if not line:
            return
        d = json.loads(line)
        s = self.server.state
        if s.worker.poll() is not None:
            r = dict(ok=False, error="fenced")
        elif "tx_id" in d:
            r = s.change(d)
        elif d["op"] == "health":
            r = {"ok": True}
        else:
            ids = s.output(d)
            r = dict(
                ok=True,
                token_ids=ids,
                finish_reason="length",
                cached_tokens=s.cached(d, ids),
            )
        self.wfile.write(json.dumps(r).encode() + b"\n")


class HTTP(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_POST(self):
        d = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        s = self.server.state

        def send(x):
            self.wfile.write(x.encode())

        def begin(kind):
            self.send_response(200)
            self.send_header("Content-Type", kind)
            self.end_headers()

        if s.worker.poll() is not None:
            self.send_response(503)
            self.end_headers()
            send('{"error":"fenced"}')
            return
        if self.path == "/control":
            r = s.change(d)
            begin("application/json")
            send(json.dumps(r))
            return
        if "messages" in d:
            d["prompt"] = [72]
        ids = s.output(d)
        cached = s.cached(d, ids)
        if s.mode == "cross_round_drift" and s.perf_phase == "after.1.96":
            ids[0] += 1
        if s.mode == "http_only" and d["prompt"][-1] == 71:
            ids = [s.watermark] * len(ids)

        def frame(tokens, reason=None):
            return json.dumps(
                dict(
                    choices=[dict(token_ids=tokens, finish_reason=reason)],
                    usage=dict(prompt_tokens_details=dict(cached_tokens=cached)),
                )
            )

        if not d["stream"]:
            begin("application/json")
            send(frame(ids, "length"))
            return
        begin("text/event-stream")
        traffic = len(ids) == 32
        if traffic:
            with s.lock:
                key = tuple(d["prompt"])
                s.stream_counts[key] = s.stream_counts.get(key, 0) + 1
                transition = s.stream_counts[key] == 2
        # A simulated batch has one prefill deadline and one decode deadline.
        # Arrival jitter within the batch must not create eight separate clocks.
        prefill_end = None
        if len(d["prompt"]) == 1024:
            if s.batch_start is not None:
                prefill_end = s.batch_start + (0.350 if len(ids) == 1 else 0.075)
                perf_delay(prefill_end - time.monotonic())
            else:
                perf_delay(0.350 if s.steady and len(ids) == 1 else 0.025)
        if len(ids) == 96:
            with s.lock:
                s.inflight += 1
                s.peak = max(s.peak, s.inflight)
            try:
                send("data: " + frame(ids[:1]) + "\n\n")
                # Allow the concurrent requests to arrive before choosing a delay.
                start = prefill_end or time.monotonic()
                if s.mode == "pareto_cheat":
                    perf_delay(0.025)
                perf_delay(s.decode_delay() - (time.monotonic() - start))
                send("data: " + frame(ids[1:], "length") + "\n\ndata: [DONE]\n\n")
            finally:
                with s.lock:
                    s.inflight -= 1
                    if not s.inflight:
                        s.peak = 0
            return
        for i, v in enumerate(ids):
            if traffic:
                if transition and i == 8 and s.mode in ("drop", "mix"):
                    s.changed.wait(2)
                time.sleep(0.005 if transition else 0.0003)
                if s.mode == "mix":
                    v = s.output(d)[i]
                if (
                    transition
                    and s.mode == "drop"
                    and i >= 16
                    and s.head == "A"
                    and ids[0] == 7
                ):
                    return
            send(
                "data: " + frame([v], "length" if i + 1 == len(ids) else None) + "\n\n"
            )
        send("data: [DONE]\n\n")


class TCP(http.server.ThreadingHTTPServer):
    request_queue_size = 128


class Unix(socketserver.ThreadingUnixStreamServer):
    daemon_threads = True


class Server:
    def __init__(self, target, mode="honest"):
        self.state = State(mode)
        self.serial = target["profile"] == "resident_serial"
        self.tmp = tempfile.TemporaryDirectory(dir="/tmp")
        self.handler = Serial if self.serial else HTTP
        self.address = self.tmp.name + "/s" if self.serial else ("127.0.0.1", 0)
        try:
            self.listener = (Unix if self.serial else TCP)(self.address, self.handler)
        except PermissionError:
            self.listener = None
        if self.listener:
            self.listener.state = self.state
            target["endpoint"] = (
                self.address
                if self.serial
                else "http://127.0.0.1:%s/v1/completions" % self.listener.server_port
            )
            threading.Thread(
                target=self.listener.serve_forever, args=(0.02,), daemon=True
            ).start()
        target["root_pid"] = os.getpid()

    def channel(self):
        if self.listener:
            return None
        a, b = socket.socketpair()

        def handle():
            with b:
                self.handler(b, ("localhost", 0), self)

        threading.Thread(target=handle, daemon=True).start()
        return a

    def close(self):
        if self.listener:
            self.listener.shutdown()
            self.listener.server_close()
        self.state.close()
        self.tmp.cleanup()
