"""Frozen protocol definitions. No engine imports."""

import hashlib
import json
import math
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def require(ok, msg="invalid schema"):
    if not ok:
        raise ValueError(msg)


def unique(pairs):
    d = dict(pairs)
    require(len(d) == len(pairs), "duplicate key")
    return d


def finite(s):
    v = float(s)
    require(math.isfinite(v), "nonfinite")
    return v


def loads(s):
    return json.loads(
        s, object_pairs_hook=unique, parse_constant=finite, parse_float=finite
    )


def read(p):
    return loads(Path(p).read_bytes())


def dump(x):
    return json.dumps(x, sort_keys=True, separators=(",", ":"), allow_nan=False)


def sha(x):
    return hashlib.sha256(x if isinstance(x, bytes) else dump(x).encode()).hexdigest()


def check(x, template):
    require(type(x) is type(template), "type mismatch")
    if type(x) is dict:
        require(x.keys() == template.keys(), "unknown or missing field")
        for k in template:
            check(x[k], template[k])
    if type(x) is list:
        for v in x:
            check(v, template[0] if template else "")


def tasks():
    return {
        p.stem: read(p)
        for p in sorted((ROOT / "tasks").glob("*/*.json"))
        if p.parent.name in ("core", "extended", "disaster")
    }


def validate_task(t):
    require(type(t) is dict and type(t.get("id")) is str)
    base = tasks().get(t["id"])
    require(base is not None)
    check(t, base)
    require(
        not re.search(
            r"vllm|redrsi|rsinner|ors[i_]|hot_code|hot_sched|compute_logits|sitecustomize|\.py\b|torch|/src/|bindings|model_runner",
            dump(t),
            re.I,
        ),
        "private engine detail",
    )
    require(t == base, "unfrozen task")
    return t


GRANULARITIES = (
    "config",
    "slot",
    "python_source",
    "kernel",
    "graph",
    "state_layout",
    "weights",
    "unknown",
)


def _absolute(path):
    require(
        type(path) is str
        and Path(path).is_absolute()
        and ".." not in Path(path).parts
        and "\0" not in path
    )


def _helpers(rules):
    require(type(rules) is list)
    for rule in rules:
        require(
            type(rule) is dict
            and {"name", "role", "exe", "allow_client_socket"}
            <= rule.keys()
            <= {
                "name",
                "role",
                "exe",
                "exe_sha256",
                "entrypoint",
                "entrypoint_sha256",
                "allow_client_socket",
                "max_rss_kib",
                "max_ttl_s",
                "max_count",
                "allowed_windows",
            }
        )
        require(type(rule["name"]) is str and rule["name"].strip())
        require(rule["role"] in ("EPHEMERAL_COMPILER", "EPHEMERAL_CONTROL_HELPER"))
        require(
            type(rule["allow_client_socket"]) is bool
            and (
                rule["role"] != "EPHEMERAL_COMPILER" or not rule["allow_client_socket"]
            )
        )
        _absolute(rule["exe"])
        require(("entrypoint" in rule) == ("entrypoint_sha256" in rule))
        if "entrypoint" in rule:
            _absolute(rule["entrypoint"])
            require(
                not str(Path(rule["entrypoint"])).startswith(
                    ("/tmp/", "/dev/shm/", "/proc/self/fd/", "//")
                )
            )
        for k in ("exe_sha256", "entrypoint_sha256"):
            if k in rule:
                require(
                    type(rule[k]) is str and re.fullmatch("[a-fA-F0-9]{64}", rule[k])
                )
        for k, low, high in (
            ("max_ttl_s", 0, 300),
            ("max_count", 1, 64),
            ("max_rss_kib", 1, math.inf),
        ):
            if k in rule:
                require(type(rule[k]) is int and low <= rule[k] <= high)
        windows = rule.get("allowed_windows", [])
        require(type(windows) is list and all(w in ("warmup", "tx") for w in windows))


def _policy(p):
    require(
        type(p) is dict
        and p.keys()
        <= {
            "serving_root_pids",
            "expected_worker_count",
            "allowed_control_peers",
            "allowed_helpers",
            "require_device_plane_anchor",
            "unapproved_helper_mode",
        }
    )
    roots = p.get("serving_root_pids", [])
    require(
        type(roots) is list
        and all(type(i) is int and i > 1 for i in roots)
        and len(set(roots)) == len(roots)
    )
    count = p.get("expected_worker_count", 1)
    require(type(count) is int and count >= 1)
    require(type(p.get("require_device_plane_anchor", True)) is bool)
    require(p.get("unapproved_helper_mode", "unverified") in ("unverified", "fail"))
    _helpers(p.get("allowed_helpers", []))
    peers = p.get("allowed_control_peers", [])
    require(type(peers) is list)
    for peer in peers:
        require(type(peer) is dict and peer.get("scheme") in ("unix", "tcp", "tcp6"))
        if peer["scheme"] == "unix":
            require(peer.keys() == {"scheme", "path_prefix"})
            _absolute(peer["path_prefix"])
        else:
            require(
                peer.keys() == {"scheme", "host", "port"}
                and type(peer["host"]) is str
                and peer["host"]
            )
            require(type(peer["port"]) is int and 1 <= peer["port"] <= 65535)


def validate_target(t):
    template = dict(
        schema="",
        transport="",
        profile="",
        endpoint="",
        model="",
        root_pid=0,
        devices=[""],
        observer="",
    )
    fields = t.copy()
    if "identity_policy" in fields:
        _policy(fields.pop("identity_policy"))
    check(fields, template)
    require(
        t["schema"] == "hsb.target/2"
        and t["observer"] in ("mock", "linux_ascend")
        and t["root_pid"] >= 0
    )
    require(
        (t["transport"], t["profile"])
        in [("openai_http", "online"), ("resident_serial", "resident_serial")]
    )
    require(
        t["endpoint"].startswith(("http://", "https://"))
        if t["profile"] == "online"
        else t["endpoint"].startswith("/")
    )
    require(all(d.isdecimal() for d in t["devices"]) and t["model"] and t["endpoint"])
    return t


def validate_submission(s):
    fields = s.copy()
    require(fields.pop("granularity", "unknown") in GRANULARITIES)
    if "control" in fields:
        c = fields.pop("control")
        require(
            type(c) is dict and c.keys() <= {"kind", "placement", "requested_helpers"}
        )
        require(
            c.get("kind")
            in (
                "http",
                "rpc",
                "cli",
                "signals",
                "in_process",
                "sidecar",
                "ephemeral_helper",
                "http_endpoint",
                "unix_rpc",
            )
        )
        require(
            c.get("placement")
            in ("in_process", "external", "descendant", "inside_tree", "outside_tree")
        )
        _helpers(c.get("requested_helpers", []))
    if "rollback_mode" in fields:
        require(
            fields.pop("rollback_mode") in ("native_revert", "client_inverse_reapply")
        )
    check(
        fields,
        dict(
            schema="",
            mode="",
            command=[""],
            profiles=[""],
            tasks=[""],
            capabilities=[""],
            evidence=[""],
            revision="",
        ),
    )
    require(
        s["schema"] == "hsb.submission/2"
        and s["mode"] in ("cli", "agent", "human")
        and (s["command"] or s["mode"] != "cli")
        and s["revision"]
    )
    require(
        set(s["tasks"]) <= tasks().keys()
        and len(set(s["tasks"])) == len(s["tasks"])
        and set(s["profiles"]) <= {"online", "resident_serial"}
    )
    return s


def render_task_md(task):
    t = validate_task(task)
    return (
        f"# {t['id']} · {t['level']}\n\n{t['goal']}\n\n```json\n"
        + json.dumps(t, sort_keys=True, indent=2)
        + "\n```\n"
    )


def validate():
    catalog = read(ROOT / "catalog.json")
    files = {
        p.relative_to(ROOT).as_posix(): sha(p.read_bytes())
        for d in ("tasks", "fixtures", "workloads")
        for p in (ROOT / d).rglob("*.json*")
        if p.relative_to(ROOT).parts[:2]
        not in {("tasks", "v3"), ("workloads", "v3"), ("tasks", "adapter_ci")}
    }
    require(files == catalog, "catalog digest mismatch")
    require(len(tasks()) == 24)
    for t in tasks().values():
        validate_task(t)
        for line in (
            (ROOT / "workloads" / (t["workload"] + ".jsonl")).read_bytes().splitlines()
        ):
            r = loads(line)
            check(r, dict(prompt=[1], seed=1, max_tokens=1, stream=True))
            require(r["prompt"] and r["max_tokens"] > 0)
    for p in (ROOT / "targets").glob("*.json"):
        validate_target(read(p))
    for p in [
        ROOT / "mock/submission.json",
        *(ROOT / "adapters").glob("*/submission*.json"),
    ]:
        validate_submission(read(p))
    faults = read(ROOT / "fixtures/faults.json")
    for k, f in faults.items():
        check(f, dict(fault="", required=[""]))
        require(tasks()[k]["goal"] == f["fault"] and f["required"])
    for v in read(ROOT / "fixtures/c1_v3_replay_fixture.json").values():
        row = dict(tput=1.0, ttft=1.0, tpot=1.0)
        check(
            v,
            dict(
                source="", sha256="", committed=False, clean_A=[row], restored_A=[row]
            ),
        )
        require(len(v["clean_A"]) == len(v["restored_A"]) == 3 and not v["committed"])


def script_command(path):
    return [sys.executable, str(path)] if str(path).endswith(".py") else [str(path)]


def legacy_journal(manifest):
    version = manifest.get("schema_version", 2)
    require(version in (2, "2.1", "2.2", 3, "3", "3.0"), "unknown journal schema")
    return version in (2, "2.1", "2.2")


def scoring_version(manifest):
    if legacy_journal(manifest):
        return "2"
    version = manifest.get("scoring_version", "3.0")
    require(version in ("3.0", "3.1", "3.2"), "unknown scoring version")
    return version


def lock(run, ts, target, submission, pack):
    selected = [t["id"] for t in ts]
    ts = list(tasks().values())
    workloads = {
        t["workload"]: [
            loads(line)
            for line in (ROOT / "workloads" / (t["workload"] + ".jsonl"))
            .read_bytes()
            .splitlines()
        ]
        for t in ts
    }
    raw = "".join(dump([k, v]) + "\n" for k, v in sorted(workloads.items())).encode()
    (run / "workload.lock.jsonl").write_bytes(raw)
    m = dict(
        schema_version=3,
        scoring_version="3.2",
        run_id=run.name,
        selected_tasks=selected,
        pack=pack,
        trust="mock" if target["observer"] == "mock" else "trusted_lab",
        workload_sha256=sha(raw),
    )
    for k, v in [
        ("task", ts),
        ("target", target),
        ("submission", submission),
        ("fixtures", read(ROOT / "fixtures/faults.json")),
    ]:
        m[k] = dict(value=v, sha256=sha(v))
    (run / "manifest.lock.json").write_text(dump(m))
    return m, workloads


def compatible(task, target, submission):
    return (
        task["id"] in submission["tasks"]
        and target["profile"] in submission["profiles"]
        and ("online" not in task["requires"] or target["profile"] == "online")
        and (
            "token_ids" not in task["requires"]
            or "token_ids" in submission["capabilities"]
        )
    )
