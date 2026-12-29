"""A judge-owned journal. Keep the returned root outside the trial directory."""

from secrets import token_hex

from hsb.spec import dump, loads, require, sha
from hsb.v3_catalog import build_blind_bundle

from .catalog import MANIFEST_SHA256, validate
from .checks import equal, identity, score


def _plan(task, workload, level, tier, nonce):
    require(level in task["autonomy_levels"] and tier in task["mutation_tiers"], "axis")
    return {
        "schema": "hsb.resident/3",
        "task": task["id"],
        "manifest": MANIFEST_SHA256,
        "public": build_blind_bundle(task)["blind_bundle_sha256"],
        "workload": sha(workload),
        "autonomy_level": level,
        "mutation_tier": tier,
        "nonce": nonce,
    }


def _events(task, evidence):
    require(
        type(evidence) is dict and evidence.keys() == {"control", "trial"},
        "paired evidence",
    )
    context = None
    for arm in ("control", "trial"):
        row = evidence[arm]
        require(
            type(row) is dict and row.keys() == {"context", "observations"},
            "arm schema",
        )
        labels = row["context"]
        require(
            type(labels) is dict
            and set(labels) == set(task["healthy_control"]["pair_on"]),
            "pair keys",
        )
        for value in labels.values():
            identity(value)
        if context is None:
            context = labels
        equal(labels, context, "unmatched control")
        yield [arm, "context", labels]
        require(type(row["observations"]) is list, "observation sequence")
        for index, event in enumerate(row["observations"]):
            yield [arm, index, event]


def seal(key, evidence, *, level=None, tier=None):
    """Trusted recorder only. Return journal bytes and a separately protected receipt."""
    task, workload = validate()[key]
    plan = _plan(
        task,
        workload,
        level if level is not None else task["autonomy_level"],
        tier if tier is not None else task["mutation_tier"],
        token_hex(16),
    )
    previous = sha(plan)
    records = [plan]
    for index, event in enumerate(_events(task, evidence)):
        record = {"seq": index, "prev": previous, "event": event}
        records.append(record)
        previous = sha(record)
    receipt = {"plan": sha(plan), "count": len(records) - 1, "head": previous}
    raw = "".join(dump(item) + "\n" for item in records).encode()
    return raw, sha(receipt)


def replay(raw, root):
    """Reject a broken chain. A valid chain can still score FAIL."""
    try:
        return _replay(raw, root)
    except (KeyError, IndexError, TypeError, AttributeError) as exc:
        raise ValueError("malformed journal") from exc


def _replay(raw, root):
    records = [loads(line) for line in raw.splitlines()]
    require(
        raw == "".join(dump(row) + "\n" for row in records).encode(), "journal encoding"
    )
    header = records[0]
    key = header["task"]
    digest = header["manifest"]
    task, workload = validate(manifest_digest=digest)[key]
    plan = _plan(
        task,
        workload,
        header["autonomy_level"],
        header["mutation_tier"],
        identity(header["nonce"]),
    )
    plan["manifest"] = digest
    equal(header, plan, "locked plan")
    previous = sha(plan)
    evidence = {arm: {"observations": []} for arm in ("control", "trial")}
    events = []
    for index, record in enumerate(records[1:]):
        event = record["event"]
        equal(record, {"seq": index, "prev": previous, "event": event}, "broken chain")
        previous = sha(record)
        arm, position, value = event
        if position == "context":
            evidence[arm]["context"] = value
        else:
            evidence[arm]["observations"].append(value)
        events.append(event)
    equal(
        root,
        sha({"plan": sha(plan), "count": len(events), "head": previous}),
        "external root",
    )
    equal(events, list(_events(task, evidence)), "event sequence")
    card = {
        "task": key,
        "track": task["track"],
        "pack": task["pack"],
        "autonomy_level": plan["autonomy_level"],
        "mutation_tier": plan["mutation_tier"],
        "root": root,
        "certifiable": False,
    }
    for arm in ("control", "trial"):
        try:
            rows = evidence[arm]["observations"]
            score(task, workload, rows)
            if arm == "control" and key == "RS06":
                require(
                    all(row[-1] == "accept" for row in rows),
                    "unreachable healthy winner",
                )
        except ValueError as exc:
            return dict(card, status="FAIL", arm=arm, reason=str(exc))
    return dict(card, status="PASS")
