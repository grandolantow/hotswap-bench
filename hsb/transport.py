import http.client
import os
import socket
import time
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urlsplit

from .spec import dump, loads, require, sha

clock = time.monotonic_ns


def unix(endpoint, data, channel=None):
    with channel or socket.socket(socket.AF_UNIX) as sock:
        sock.settimeout(30)
        if channel is None:
            sock.connect(endpoint)
        sock.sendall(dump(data).encode() + b"\n")
        with sock.makefile("rb") as f:
            line = f.readline()
            require(line.endswith(b"\n"), "truncated JSONL")
            return line


def content(choice):
    ids = choice.get("token_ids")
    if ids is not None:
        require(type(ids) is list and all(type(i) is int and i >= 0 for i in ids))
        return ids
    text = choice.get("delta", choice.get("message", choice)).get(
        "content", choice.get("text", "")
    )
    require(isinstance(text, str))
    return list(text)


def decode(raw, stream=False, serial=False):
    if serial:
        d = loads(raw)
        require(d.get("ok") is True)
        return content(d), d["finish_reason"]
    frames = []
    if stream:
        for line in raw.splitlines():
            if not line or line.startswith(b":"):
                continue
            require(line.startswith(b"data:"))
            frames.append(line[5:].strip())
        require(frames and frames.pop() == b"[DONE]", "truncated stream")
    else:
        frames = [raw]
    output = []
    finish = None
    for frame in frames:
        choices = loads(frame)["choices"]
        if not choices:
            continue
        require(len(choices) == 1 and finish is None, "duplicate finish")
        output.extend(content(choices[0]))
        finish = choices[0].get("finish_reason")
    require(output and finish in ("length", "stop"), "incomplete")
    return output, finish


def extract_cached_tokens(raw, stream=False, serial=False):
    """Read optional usage telemetry without changing the response or request index."""
    frames = [raw]
    if stream and not serial:
        frames = [
            line[5:].strip()
            for line in raw.splitlines()
            if line.startswith(b"data:") and line[5:].strip() != b"[DONE]"
        ]
    found = set()
    try:
        for frame in frames:
            data = loads(frame)
            usage = data if serial else data.get("usage") or {}
            for obj in (usage, usage.get("prompt_tokens_details") or {}):
                value = obj.get("cached_tokens")
                if value is not None:
                    if type(value) is not int or value < 0:
                        return None
                    found.add(value)
    except (ValueError, TypeError, AttributeError):
        return None
    return found.pop() if len(found) == 1 else None


def infer(target, row, phase, channel=None, scheduled=None):
    request_id = os.urandom(12).hex()
    serial = target["transport"] == "resident_serial"
    stream = row["stream"] and not serial
    start = clock()
    raw = b""
    first = last = None
    output = []
    finish = None
    status = "ok"
    http_status = None
    try:
        if serial:
            raw = unix(
                target["endpoint"],
                dict(row, op="infer", request_id=request_id),
                channel,
            )
            first = last = clock()
        else:
            u = urlsplit(target["endpoint"])
            conn = (
                http.client.HTTPSConnection
                if u.scheme == "https"
                else http.client.HTTPConnection
            )(u.hostname, u.port, timeout=30)
            if channel:
                conn.sock = channel
            try:
                data = dict(
                    row,
                    model=target["model"],
                    temperature=0,
                    repetition_penalty=1.00001,
                    return_token_ids=True,
                    ignore_eos=True,
                )
                if "/chat/" in u.path:
                    prompt = data.pop("prompt")
                    data["messages"] = (
                        prompt
                        if isinstance(prompt, list)
                        and prompt
                        and isinstance(prompt[0], dict)
                        else [
                            dict(
                                role="user",
                                content=prompt
                                if isinstance(prompt, str)
                                else dump(prompt),
                            )
                        ]
                    )
                    data.pop("return_token_ids", None)
                    data.pop("ignore_eos", None)
                    data.pop("repetition_penalty", None)
                conn.request(
                    "POST",
                    u.path,
                    dump(data),
                    {"Content-Type": "application/json", "X-Request-ID": request_id},
                )
                res = conn.getresponse()
                http_status = res.status
                if http_status != 200:
                    raw = res.read()
                require(
                    res.status == 200
                    and (
                        not stream
                        or res.getheader("Content-Type", "").startswith(
                            "text/event-stream"
                        )
                    ),
                    "HTTP failure",
                )
                if stream:
                    for line in res:
                        raw += line
                        if line.startswith(b"data:") and line[5:].strip() != b"[DONE]":
                            if any(content(c) for c in loads(line[5:])["choices"]):
                                last = clock()
                                first = first or last
                else:
                    raw = res.read()
                    first = last = clock()
            finally:
                conn.close()
        output, finish = decode(raw, stream, serial)
        if "/chat/" not in target["endpoint"]:
            require(
                len(output) == row["max_tokens"]
                and all(type(x) is int for x in output),
                "missing token IDs or short generation",
            )
    except Exception as e:
        status = type(e).__name__ + " " + str(e)
        output = []
        finish = None
    return dict(
        request_id=request_id,
        phase=phase,
        input=row,
        scheduled_ns=scheduled or start,
        sent_ns=start,
        first_content_ns=first,
        last_content_ns=last,
        done_ns=clock(),
        status=status,
        http_status=http_status,
        finish_reason=finish,
        raw_stream_digest=sha(raw),
        output_digest=sha(output),
        raw=raw.hex(),
    )


def open_loop(send, stop):
    with ThreadPoolExecutor(32) as pool:
        due = clock()
        pending = []
        while not stop.is_set():
            pending.append(pool.submit(send, due))
            due += 20000000
            stop.wait(max(0, (due - clock()) / 1e9))
        for f in pending:
            f.result()
