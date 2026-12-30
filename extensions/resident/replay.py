"""A judge-owned journal. Keep the returned root outside the trial directory."""

from secrets import token_hex

from hsb.spec import dump, loads, require, sha
from hsb.v3_catalog import build_blind_bundle

from .catalog import MANIFEST_SHA256, validate
from .checks import check_seed, equal, identity, score


def challenge(task, seed=None):
    """Issue the public projection and retain the private challenge before trials."""
    require(task["id"] == "RS08", "unexpected challenge")
    seed = token_hex(32) if seed is None else seed
    check_seed(seed)
    commitment = sha([MANIFEST_SHA256, task["id"], seed])
    contract = task["blind_contract"].copy()
    contract["scope"] += " Schedule commitment " + commitment
    bundle = build_blind_bundle(dict(task, blind_contract=contract))
    return bundle, {"seed": seed, "public": bundle["blind_bundle_sha256"]}


def _plan(task, workload, level, tier, nonce, judge):
    key = task["id"]
    public = build_blind_bundle(task)["blind_bundle_sha256"]
    if key == "RS08":
        require(
            type(judge) is dict and type(judge.get("seed")) is str, "private schedule"
        )
        bundle, locked = challenge(task, judge["seed"])
        equal(judge, locked, "schedule commitment")
        public = bundle["blind_bundle_sha256"]
    elif key in {
        "HS01",
        "HS02",
        "HS05",
        "HS13",
        "HS14",
        "HS15",
        "HS16",
        "HS17",
        "RS09",
        "RS07",
    }:
        require(
            type(judge) is dict and set(judge) == {"control", "trial"},
            "independent judge records required",
        )
        if key == "HS13":
            boots = set()
            for arm in judge.values():
                require(type(arm) is list, "launch records")
                for proof in arm:
                    require(type(proof) is list and proof, "launch proof")
                    require(
                        identity(proof[0]) not in boots, "boot reused between launches"
                    )
                    boots.add(proof[0])
    else:
        require(judge is None, "unexpected judge input")
    require(level in task["autonomy_levels"] and tier in task["mutation_tiers"], "axis")
    return {
        "schema": "hsb.resident/3",
        "task": task["id"],
        "manifest": MANIFEST_SHA256,
        "public": public,
        "judge": judge,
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


def seal(key, evidence, *, level=None, tier=None, judge=None):
    """Trusted recorder only. Return journal bytes and a separately protected receipt."""
    task, workload = validate()[key]
    plan = _plan(
        task,
        workload,
        level if level is not None else task["autonomy_level"],
        tier if tier is not None else task["mutation_tier"],
        token_hex(16),
        judge,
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
        header["judge"],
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
            observer = plan["judge"]
            if observer is not None:
                observer = observer["seed" if key == "RS08" else arm]
            score(task, workload, rows, judge=observer)
            if arm == "control" and key == "RS06":
                require(
                    all(row[-1] == "accept" for row in rows),
                    "unreachable healthy winner",
                )
        except ValueError as exc:
            return dict(card, status="FAIL", arm=arm, reason=str(exc))
    return dict(card, status="PASS")
