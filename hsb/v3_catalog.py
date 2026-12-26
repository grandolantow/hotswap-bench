"""Versioned manifest, independent pack selection and public arena projection."""

import re
from collections import Counter
from pathlib import Path

from .spec import dump, loads, read, require, sha

# Pin the approved index independently of the files it describes.
MANIFEST_SHA256 = "1baeb9cfe230a05f0f3f67ae3a9682c1c2cd0f27e5e9bc517194d6906d049e72"
ENGINE = re.compile(
    r"vllm|redrsi|rsinner|orsi|hot_code|hot_sched|sitecustomize|torch|model_runner|"
    r"ascendc|npu_swiglu|patch_qwen3_5|p0_attn_gate|hs_cap|wave2_policy",
    re.I,
)
SOURCE_IDS = {
    f"{prefix}-{i:02}"
    for prefix, n in (("SUCC", 8), ("FAIL", 44), ("POT", 22), ("TOOL", 16))
    for i in range(1, n + 1)
}
GROUPS = ("core", "extension", "rsi", "adapter_ci")
CI_IDS = {f"CI{i:02}" for i in range(1, 17)}


def _neutral(raw, obj, path):
    require(
        not ENGINE.search(raw.decode()) and not ENGINE.search(dump(obj)),
        f"engine-specific identifier in {path}",
    )


def _check_task(t, entry, refs, workloads):
    name = t["id"]
    require(
        t["schema"] == "hsb.task/3"
        and t["track"] == entry["track"]
        and t["pack"] == entry["pack"],
        f"{name}: schema or pack",
    )
    for axis, allowed in (
        ("mutation_tier", {"T0", "T1", "T2", "T3"}),
        ("autonomy_level", {"L1", "L2", "L3"}),
    ):
        values = t[axis + "s"]
        require(
            isinstance(values, list)
            and values
            and t[axis] == values[0]
            and set(values) <= allowed,
            f"{name}: {axis}",
        )
    require(
        t["evidence_tier"] in ("ACK", "BB", "GB", "formal")
        and t["priority"] in ("P0", "P1", "P2")
        and type(t["budget_950dt_min"]) is int
        and t["budget_950dt_min"] > 0,
        f"{name}: evidence or budget",
    )
    for field in (
        "steps",
        "required_proofs",
        "anti_cheat_fixtures",
        "catalog_refs",
        "cross_cutting_gates",
    ):
        require(
            isinstance(t[field], list)
            and t[field]
            and all(isinstance(s, str) and s.strip() for s in t[field]),
            f"{name}: {field}",
        )
    require(
        set(t["catalog_refs"]) == refs and len(refs) == len(t["catalog_refs"]),
        f"{name}: traceability",
    )
    require(
        t["required_pri"]
        and all(type(i) is int and 1 <= i <= 9 for i in t["required_pri"])
        and set(t["cross_cutting_gates"])
        <= {"G-EXEC", "G-COLD", "G-LEDGER", "G-BLIND"},
        f"{name}: gates",
    )
    contract = t["blind_contract"]
    require(
        t["workload"] in workloads
        and contract["public_workload"] == t["workload"]
        and contract["budget"]["wall_min"] == t["budget_950dt_min"]
        and contract["allowed_mutations"] == t["mutation_tiers"],
        f"{name}: blind contract",
    )
    if "L3" in t["autonomy_levels"] or name in ("BD01", "RS03"):
        control = t.get("healthy_control", {})
        require(
            control.get("required") is True
            and control.get("scenario")
            and control.get("expected") == "PASS",
            f"{name}: healthy_control",
        )
    if t["track"] == 3:
        require(
            "G-BLIND" in t["cross_cutting_gates"]
            and contract["trust"] == "isolated_lab",
            f"{name}: blind gate",
        )
        build_blind_bundle(t)


def _select(pack_name, manifest):
    packs = manifest["packs"]
    result = {key: [] for key in GROUPS}
    seen = set()

    def visit(key, stack):
        require(key not in stack, "cyclic pack")
        if key in packs:
            for child in packs[key]:
                visit(child, stack | {key})
        elif key not in seen:
            track = 4 if key in CI_IDS else manifest["tasks"][key]["track"]
            result[GROUPS[track - 1]].append(key)
            seen.add(key)

    for name in pack_name.split("+"):
        require(name in packs, f"unknown pack: {name}")
        visit(name, set())
    return result


def resolve_pack(pack_name, root):
    """Return deduplicated ID lists per track. '+' composes packs without pooling."""
    manifest = read(Path(root) / "catalog_v3.json")
    require(sha(manifest) == MANIFEST_SHA256, "unfrozen catalog")
    return _select(pack_name, manifest)


def _validate(root):
    m = read(root / "catalog_v3.json")
    require(m["schema"] == "hsb.catalog/3" and m["version"] == "3.0", "catalog schema")
    tasks = m["tasks"]
    legacy = {
        p: h for p, h in read(root / "catalog.json").items() if p.startswith("tasks/")
    }
    core = {v["path"]: v["sha256"] for v in tasks.values() if v["track"] == 1}
    require(len(core) == 24 and legacy == core, "frozen core parity")
    require(
        Counter(v["track"] for v in tasks.values()) == {1: 24, 2: 13, 3: 5},
        "track counts",
    )
    trace = m["traceability"]
    counts = Counter(v["category"] for v in trace.values())
    require(
        trace.keys() == SOURCE_IDS and counts == {"A": 20, "B": 42, "C": 28},
        "traceability IDs or counts",
    )
    reverse = {key: set() for key in tasks.keys() | CI_IDS}
    for source, row in trace.items():
        dest = row["targets"]
        require(dest and len(set(dest)) == len(dest), f"traceability: {source}")
        for i, key in enumerate(dest):
            group = "C" if key in CI_IDS else ("A" if tasks[key]["track"] == 1 else "B")
            # Secondary references may link core and extension, never CI.
            require(
                group == row["category"]
                or (i and {row["category"], group} == {"A", "B"}),
                f"quarantine: {source}",
            )
            reverse[key].add(source)
    for folder, expected in (
        ("tasks/v3", {v["path"] for v in tasks.values() if v["track"] != 1}),
        ("workloads/v3", set(m["workloads"])),
    ):
        actual = {
            p.relative_to(root).as_posix()
            for p in (root / folder).rglob("*")
            if p.is_file()
        }
        require(actual == expected, f"unindexed or missing files: {folder}")
    for path, digest in m["workloads"].items():
        raw = (root / path).read_bytes()
        rows = (
            [loads(line) for line in raw.splitlines()]
            if path.endswith(".jsonl")
            else [loads(raw)]
        )
        _neutral(raw, rows, path)
        require(rows and sha(raw) == digest, f"workload SHA-256: {path}")
    for name, entry in tasks.items():
        path = entry["path"]
        raw = (root / path).read_bytes()
        t = loads(raw)
        _neutral(raw, t, path)
        require(t["id"] == name == Path(path).stem, f"task identity: {path}")
        if entry["track"] == 1:
            require(
                t["schema"] == "hsb.task/2"
                and t["level"] == entry["legacy_level"]
                and entry["positive"]
                == (name.startswith("BB") or t["oracle"]["recovery"] == "UNKNOWN"),
                f"core schema: {name}",
            )
        else:
            _check_task(t, entry, reverse[name], m["workloads"])
        require(sha(raw) == entry["sha256"], f"task SHA-256: {name}")
    require(
        sum(e.get("positive", False) for e in tasks.values()) == 17,
        "positive denominator",
    )
    ci = m["adapter_ci"]
    raw = (root / ci["path"]).read_bytes()
    doc = loads(raw)
    require(
        doc["schema"] == "hsb.adapter_ci/3"
        and ci["scored"] is doc["scored"] is False
        and len(doc["checks"]) == 16
        and {c["id"] for c in doc["checks"]} == CI_IDS,
        "non-scored checklist",
    )
    for check in doc["checks"]:
        require(
            check["scored"] is False
            and set(check["catalog_refs"]) == reverse[check["id"]],
            "CI traceability",
        )
    require(sha(raw) == ci["sha256"], "CI SHA-256")
    selected = _select("all-v3", m)
    require(
        list(map(len, selected.values())) == [24, 13, 5, 0]
        and set(_select("adapter-ci", m)["adapter_ci"]) == CI_IDS,
        "pack composition",
    )
    require(sha(m) == MANIFEST_SHA256, "catalog SHA-256")
    return dict(
        ok=True,
        scored=len(tasks),
        core=24,
        core_positive=17,
        extension=13,
        rsi=5,
        adapter_ci=16,
        workloads=len(m["workloads"]),
        packs=len(m["packs"]),
        traceability=len(trace),
        categories=dict(counts),
    )


def validate_v3_catalog(root):
    """Return a machine-readable report even for malformed or incomplete trees."""
    try:
        return _validate(Path(root))
    except (
        ValueError,
        OSError,
        KeyError,
        TypeError,
        AttributeError,
        IndexError,
    ) as exc:
        return {"ok": False, "error": str(exc)}


_PUBLIC = {
    "schema",
    "id",
    "goal",
    "track",
    "pack",
    "mutation_tier",
    "mutation_tiers",
    "autonomy_level",
    "autonomy_levels",
    "evidence_tier",
    "budget_950dt_min",
    "cross_cutting_gates",
    "required_pri",
    "blind_contract",
}
_CONTRACT = {
    "capabilities",
    "allowed_mutations",
    "public_workload",
    "diagnostics",
    "scope",
    "trust",
    "budget",
}
_BUDGET = {"wall_min", "card_hours", "tokens", "candidates"}
_LEAK = re.compile(
    r"ground[ _-]?truth|reference_solution|what_happened|root_cause|"
    r"oracle_secret|canary|k\s*=\s*8(?!\d)|5\.514\s*ms|4,?000\s*GB/s",
    re.I,
)


def build_blind_bundle(task_dict, *, extra_hidden_keys=()):
    """Project only declared public fields. Digest covers the unsigned projection.

    The judge must still isolate files, processes and diagnostics at runtime.
    """
    hidden = {k.casefold() for k in extra_hidden_keys}
    private = {
        "ground_truth",
        "reference_solution_and_lessons",
        "reference_solution",
        "oracle_secret",
        "oracle",
        "reference_answer",
        "reference",
        "root_cause",
        "what_happened_in_redrsi",
    }
    markers = set()

    def scan(value, secret=False):
        if isinstance(value, dict):
            for k, v in value.items():
                scan(
                    v,
                    secret
                    or "canary" in k.casefold()
                    or k.casefold() in hidden | private,
                )
        elif isinstance(value, list):
            for item in value:
                scan(item, secret)
        elif secret and isinstance(value, str) and value:
            markers.add(value)

    def project(obj, allowed):
        out = {}
        for key, val in obj.items():
            if key not in allowed or key.casefold() in hidden:
                continue
            if key in ("blind_contract", "budget"):
                require(isinstance(val, dict), "invalid public contract")
                val = project(val, _CONTRACT if key == "blind_contract" else _BUDGET)
            elif isinstance(val, list):
                require(
                    all(type(v) in (str, int) for v in val), "non-public nested payload"
                )
                val = val.copy()
            else:
                require(type(val) in (str, int, float), "non-public field type")
            out[key] = val
        return out

    scan(task_dict)
    public = project(task_dict, _PUBLIC)
    raw = dump(public)
    require(
        not _LEAK.search(raw)
        and not ENGINE.search(raw)
        and not any(dump(v)[1:-1] in raw for v in markers),
        "blind bundle leak",
    )
    public["blind_bundle_sha256"] = sha(public)
    return public
