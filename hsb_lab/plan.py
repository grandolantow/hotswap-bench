"""Generate a private, repeatable schedule before launching any engine."""

import random
import secrets

from . import FAULTS, TRACKS, check, digest


def make_plan(engines, rounds, cycles, contract, tolerance):
    check(rounds >= 1 and cycles >= 1 and tolerance >= 0 and engines, "invalid plan")
    groups = []
    for _ in range(rounds):
        names = list(engines)
        random.SystemRandom().shuffle(names)
        xs = [secrets.randbelow(32000) for _ in range(16)]
        groups.append(
            {
                "order": names,
                "inputs": [xs, xs[:-1] + [(xs[-1] + 1) % 32000]],
                "seed": secrets.randbits(32),
            }
        )
    return {
        "schema": "hsb-lab/1",
        "nonce": secrets.token_hex(24),
        "engines": engines,
        "groups": groups,
        "cycles": cycles,
        "contract": contract,
        "tolerance": tolerance,
    }


def jobs(plan):
    for n, g in enumerate(plan["groups"]):
        for name in g["order"]:
            eng = plan["engines"][name]
            for track in TRACKS:
                if track not in eng["tracks"]:
                    continue
                modes = ["coldA", "coldB", "hot"]
                if track == eng["tracks"][0]:
                    modes.extend(FAULTS)
                    modes.append("traffic")
                for mode in modes:
                    key = [n, name, track, mode]
                    yield key, schedule(plan, key, g, eng, track, mode)


def schedule(plan, key, g, eng, track, mode):
    def op(operation, **kw):
        req = dict(op=operation, id=digest([plan["nonce"], key, len(rows)]), **kw)
        rows.append(req)
        return req["id"]

    def update(version, fault=None, tx=None):
        tx = tx or digest([key, plan["nonce"], "tx", len(rows)])
        op("update", version=version, tx=tx, fault=fault)
        return tx

    def probes():
        for xs in g["inputs"]:
            for _ in range(2):
                op("infer", input=xs)

    rows = []
    op(
        "init",
        version="B" if mode == "coldB" else "A",
        track=track,
        ranks=eng["ranks"],
        config=dict(seed=g["seed"], **eng["config"]),
    )
    if mode.startswith("cold"):
        probes()
    elif mode == "hot":
        probes()
        for _ in range(plan["cycles"]):
            for version in ("B", "A"):
                update(version)
                probes()
    elif mode == "traffic":
        for j in range(2 * plan["cycles"]):
            xs = g["inputs"][j % 2]
            op("start_stream", input=xs)
            op("finish_stream")
            op("start_stream", input=xs)
            if plan["contract"] == "drain":
                op("finish_stream")
            update("A" if j % 2 else "B")
            if plan["contract"] != "drain":
                op("finish_stream")
    else:
        if mode == "duplicate":
            tx = update("B")
            update("A")
            update("B", tx=tx)
        else:
            update("B", fault=mode)
        probes()
    return rows
