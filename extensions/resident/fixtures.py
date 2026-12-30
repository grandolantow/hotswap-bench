"""Deterministic offline witness traces and named counterexamples, independent of scoring."""

from copy import deepcopy

from hsb.spec import require, sha


def _routes():
    rows = []
    for i, version in enumerate("ABCA"):
        key = f"route{i}"
        route = [key, f"route{i - 1}" if i else None, version, i]
        steps = [
            [[[key, version, j, "target", j + 1]], [[key, j, j + 1]]] for j in range(3)
        ]
        rows.append([route, steps])
    return rows


def _delivery():
    streams = []
    for n in (9, 33, 1024):
        ticks = [[i, 3 * i, 300 + i * 7] for i in range(n)]
        ticks[-1][-1] += 9
        gaps = n - 1
        total = gaps * 7 + 9
        streams.append(
            [
                "monotonic_ns",
                ticks,
                "before_reduce",
                [gaps, total, [total, gaps], 16 if n == 9 else 7],
            ]
        )
    return streams


def _dispatch():
    rows = []
    for cycle, version in enumerate("ABA"):
        for rank in (0, 1):
            for i in range(6):
                for seg in ("input", "body", "output"):
                    rev = version if seg == "body" else "A"
                    key = f"{rank}/{seg}/{i % 2}/{rev}"
                    rows.append(
                        [
                            [cycle, rank, i, seg, i % 2, [16, 32]],
                            [key, rev, "pool/" + key, "ptr/" + key],
                        ]
                    )
    return rows


def _retry():
    rows = []
    for k, cut in enumerate(("before_append", "after_append")):
        key = f"proposal{k}"
        receipt = ["receipt", key, f"result{k}"]
        append = ["append", key, receipt[-1]]
        row = [
            ["attempt", key, "one"],
            ["witness", key],
            ["no_space", key, cut],
            ["attempt", key, "two"],
            receipt,
            receipt.copy(),
        ]
        row.insert(2 if k else 4, append)
        rows.append(row)
    return rows


def _restore():
    reference = list(range(320))
    shards = ["left", "right"]
    reads = [["read", "left"], ["read", "right"]]
    probes = []
    for k in range(3):
        offered = [[0, "g", "left", 130752], [1, "g", "right", 130752 - k]]
        probes.append(
            [
                f"reader{k}",
                offered if k < 2 else [],
                shards.copy() if k == 0 else [],
                deepcopy(reads) if k < 2 else [],
                [130752, 64, 131072, 0],
                reference.copy(),
            ]
        )
    return [["writer", "g", shards], reference, probes]


def _handles():
    events = [
        ("map", "parent", 0, "init"),
        ("hold", "parent", 0, "init"),
        ("queue", "old", 0, None),
        ("advance", "B", 1, None),
        ("advance", "A", 2, None),
        ("queue", "current", 2, None),
        ("subscribe", "left", 2, "current"),
        ("subscribe", "right", 2, "current"),
        ("queue", "next", 2, None),
        ("cancel", "left", 2, "current"),
        ("complete", "current", 2, "v2"),
        ("deliver", "right", 2, "v2"),
        ("map", "current", 2, "v2"),
        ("publish", "current", 2, "v2"),
        ("complete", "old", 0, "v1"),
        ("discard", "old", 0, "v1"),
        ("complete", "next", 2, "v3"),
        ("defer", "next", 2, "v3"),
        ("drain", "parent", 0, "init"),
        ("unmap", "parent", 0, "init"),
        ("map", "next", 2, "v3"),
        ("publish", "next", 2, "v3"),
    ]
    return [[op, name, epoch, "step", image] for op, name, epoch, image in events]


def _leases():
    return [
        [kind, lease, member, send * 1_000_000, arrival * 1_000_000]
        for kind, lease, member, send, arrival in (
            ("open", "old", None, 0, 0),
            ("vote", "old", 0, 4, 5),
            ("vote", "old", 1, 95, 100),
            ("fence", "old", None, 105, 105),
            ("open", "new", None, 110, 110),
            ("vote", "new", 0, 110, 111),
            ("vote", "old", 1, 95, 112),
            ("vote", "new", 1, 111, 113),
            ("admit", "new", None, 114, 114),
        )
    ]


def _cleanup():
    rows = []
    for regime, actions in enumerate(
        (
            ["block", "block", "admit", "running", "running"],
            ["block", "block", "block", "rebuild", "admit"],
        )
    ):
        rows.append(
            [
                [
                    i * 10_000_000,
                    [[0, True, True], [1, i >= (4 if regime else 1), i >= 2]],
                    action,
                    [30_000_000, 39_000_000, [0, 1]] if regime and i == 4 else None,
                ]
                for i, action in enumerate(actions)
            ]
        )
    return rows


def _selection():
    rows = []
    for req, rev in enumerate("ABB"):
        request = f"holdout{req}"
        steps = []
        for pos in range(40):
            ticket = [request, rev, pos]
            scores = [3, 4, 9, 4, 2, 8, 100, 101]
            ids = [2, 5, 1]
            if pos % 2:
                scores[2], scores[5] = scores[5], scores[2]
                ids = [5, 2, 1]
            if req:
                other = 0 if req == 1 else 4
                scores[2], scores[other] = scores[other], scores[2]
                ids[ids.index(2)] = other
            steps.append(
                [
                    scores,
                    [ticket.copy(), ids.copy()],
                    [[slot, ticket.copy(), ids.copy()] for slot in ("left", "right")],
                ]
            )
        rows.append([request, steps])
    rows.append(
        [
            [
                [1, 2, 3],
                [4, 5, 6, 7, 8, 9, 10, 11, 12, 13],
                [1, 4, 0, 2, 6, 3, 9, 5, 8, 7],
                [5, 8, 4],
                [5, 8, 4, 6, 10, 7, 0, 1, 3, 2, 13, 9, 12, 11],
            ],
            [
                [0, 3],
                [0, 1, 2, 3, 12, 13],
                [0, 4, 3, 5, 1, 2],
                [0, 12, 3],
                [0, 12, 3, 4, 5, 8, 13, 6, 1, 10, 11, 7, 9, 2],
            ],
            [
                [1, 0],
                [4, 5, 6, 7, 0, 1, 2, 3],
                [0, 4, 5, 6, 7, 1, 2, 3],
                [4, 0, 1],
                [4, 0, 8, 13, 12, 1, 11, 2, 3, 9, 10, 5, 6, 7],
            ],
        ]
    )
    return rows


def _dependencies():
    rows = []
    for n in range(6):
        graph = {
            "alternate": [sha("route"), ["conditional", "entry"]],
            "conditional": [sha("conditional" + str(int(n >= 3) + int(n >= 5))), []],
            "entry": [sha("source"), ["helper"]],
            "helper": [sha("helper"), ["leaf"]],
            "leaf": [sha("new" if n >= 2 else "old"), []],
            "unrelated": [sha(n > 0), []],
        }
        omit = {"unrelated"} if n >= 4 else {"unrelated", "alternate", "conditional"}
        deps = {k: v for k, v in graph.items() if k not in omit}
        rows.append(
            [graph, deepcopy(deps), deepcopy(deps), sha(deps) if n in (1, 3) else None]
        )
    return rows


def _pairs():
    rows = []
    tick = 0
    for parent, boot in (("P", "first"), ("Q", "second"), ("P", "restart")):
        stages = []
        for stage, n in enumerate((6, 6, 8, 1)):
            pairs = []
            for i in range(n):
                arms = []
                for arm in "BA" if i % 2 else "AB":
                    candidate = stage > 0 and arm == "B"
                    duration = 960 if candidate else 1000
                    if boot == "restart" and stage == 0 and arm == "B":
                        duration = 1010
                    arms.append(
                        [
                            parent,
                            arm,
                            parent + "+" if candidate else parent,
                            tick,
                            [duration] * (1023 if stage == 3 else 20),
                        ]
                    )
                    tick += 30000000
                pairs.append([f"{boot}/{stage}/{i}", arms])
            stages.append(pairs)
        peers = [[boot, rank, [1000] * 1023, [960] * 1023] for rank in (1, 2)]
        rows.append([stages, peers, "accept"])
    return rows


def _tails():
    rows = []
    for rank, hot in enumerate((1000, 2000)):
        windows = []
        for window, start in (("first", 0), ("steady", 20)):
            cold = 1050 if rank == 0 else 1800
            windows.append(
                [
                    ["hot", rank, window, "winner", start, [hot] * 20],
                    ["cold", rank, window, "winner", start, [cold] * 20],
                    [
                        "parent",
                        rank,
                        window,
                        "reference",
                        start,
                        [1010 if rank == 0 else 1800] * 20,
                    ],
                ]
            )
        rows.append(windows)
    return [
        "winner",
        rows,
        [
            ["both", True, "pass"],
            ["warm_stop", False, "not_reached"],
            ["parent_stop", True, "fail"],
        ],
    ]


def tail_lock(rows):
    return sha([rows[0], [[[pair[0], pair[2]] for pair in group] for group in rows[1]]])


def _inventory():
    startup = [[0, [90, 110, 150]], [1, [90, 110, 150]]]
    trials = []
    for request, slots, charge, need, opens, growth, action in (
        (["large", "x", 25, "probe"], 2, 16, 1, [], 0, "refuse"),
        (["one", "y", 8, "rollback"], 2, 16, 1, ["one"], 6, "rollback"),
        (["alias", "y", 8, "suppress"], 3, 24, 0, [], 6, "suppress"),
        (["two", "y", 8, "bad_export"], 3, 24, 1, ["two"], 10, "bad_export"),
        (["three", "z", 8, "probe"], 4, 32, 1, [], 10, "refuse"),
        (["one", "y", 8, "rollback"], 4, 32, 0, [], 16, "rollback"),
        (["one", "y", 8, "publish"], 4, 32, 0, [], 16, "publish"),
        (["one", "y", 8, "pretrial"], 4, 32, 0, [], 17, "recycle"),
    ):
        votes = [
            [0, slots, charge, need, opens.copy(), None, [90, 112, 154]],
            [1, slots, charge, need, opens.copy(), None, [90, 110, 150 + growth]],
        ]
        trials.append([request, votes, action])
    rows = [startup, trials]
    inventory_proofs(rows)
    return rows


def inventory_proofs(rows):
    startup, trials = rows
    for rank, start in startup:
        retained = {"base": 8, "helper": 8}
        last = start
        for _, votes, _ in trials:
            vote = votes[rank]
            after = vote[-1]
            for name in vote[4]:
                retained[name] = 8
            vote[5] = [
                [x - y for x, y in zip(after, last)],
                [x - y for x, y in zip(after, start)],
                retained.copy(),
                len(retained),
                sum(retained.values()),
            ]
            last = after


def _layout():
    transfers = [[2, 4], [4, 6], [6, 16], [10, 8], [12, 10], [14, 20]]
    readers = [[i, [4, 6, 16, 8, 10, 20]] for i in (0, 1)]
    return [
        ["boundary", "capture", transfers, readers],
        ["offset", "reject_before_capture", [], []],
        ["alias", "reject_before_capture", [], []],
        [
            "narrow",
            "capture",
            [[1, 2], [2, 12], [4, 5], [5, 15], [7, 8], [8, 18]],
            [[i, [2, 12, 5, 15, 8, 18]] for i in (0, 1)],
        ],
        [
            "wide",
            "capture",
            [[0, 0], [4, 4], [8, 8], [12, 32], [20, 16], [24, 20], [28, 24], [32, 48]],
            [[i, [0, 4, 8, 32, 16, 20, 24, 48]] for i in (0, 1)],
        ],
        ["source_short", "reject_before_capture", [], []],
        [
            "slice_rows",
            "capture",
            [[2, 10], [4, 12], [6, 22], [10, 6], [12, 8], [14, 18]],
            [[i, [10, 12, 22, 6, 8, 18]] for i in (0, 1)],
        ],
        [
            "slice_columns",
            "capture",
            [[2, 22], [4, 6], [6, 8], [10, 26], [12, 10], [14, 12]],
            [[i, [22, 6, 8, 26, 10, 12]] for i in (0, 1)],
        ],
        ["slice_overflow", "reject_before_install", [], []],
        [
            "slice_flat",
            "capture",
            [[2, 22], [4, 6], [6, 8], [10, 26], [12, 10], [14, 12]],
            [[i, [22, 6, 8, 26, 10, 12]] for i in (0, 1)],
        ],
    ]


def _collective():
    warm = [0, "warmup", "shared", [[rank, 4, 0] for rank in range(4)]]
    capture = [1, "capture", "shared", [[rank, 5, 0] for rank in range(4)]]
    replay = [2, "first_replay", "shared", [[rank, 6, 0] for rank in range(4)]]
    split = [1, "capture", "shared", [[0, 5, 6], [1, 6, 9], [2, 6, 9], [3, 5, 6]]]
    return [
        ["aligned", [warm, capture, replay], ["replayed", None, 82]],
        ["split", [deepcopy(warm), split], ["fenced", 1, None]],
        [
            "delayed",
            [
                ["auxiliary", "primary"],
                [
                    [0, 20, 24, 5, 6, True],
                    [1, 26, 30, 6, 0, False],
                    [2, 27, 31, 6, 0, False],
                    [3, 21, 25, 5, 6, True],
                ],
                [[rank, 5, 0] for rank in range(4)],
            ],
            ["fenced", "primary", None],
        ],
    ]


def _campaign():
    attempts = [
        ["p", "a", ["enter", "witness", "match", "keep"], 57],
        ["p", "b", ["enter", "witness", "match", "restore", "restored"], 65],
        ["p", "c", ["enter", "exit"], None],
        ["q", "a", ["enter", "witness", "exit"], None],
        ["q", "d", ["compile"], None],
        ["q", "e", ["enter", "witness", "match", "recycle"], 67],
        ["r", "f", ["enter", "witness", "exit"], None],
        ["s", "a", ["enter", "witness", "match", "keep"], 60],
        ["s", "g", ["enter", "witness", "mismatch", "restore", "restored"], None],
        ["s", "h", ["refuse"], None],
    ]
    return [attempts, [[4, 8], [2, 2], [2, 1]], snapshots(attempts)]


def snapshots(attempts):
    records = [["interrupted", None, "prefill_stop", 0, []]]
    for run, proposal, events, _ in attempts:
        records.extend(
            [
                [run, proposal, "pending", 0, []],
                [run, proposal, "final", 1, events.copy()],
            ]
        )
    for index in (9, 2):
        run, proposal, events, _ = attempts[index]
        records.append([run, proposal, "amend", 2, events.copy()])
    return records


def _intents():
    return [
        "resident",
        [
            ["a", True, "completed", "fresh", "obsolete"],
            ["b", False, "skipped", None, "obsolete"],
            ["c", True, "cancelled", None, "obsolete"],
            ["d", True, "failed", None, "obsolete"],
        ],
    ]


def _prebuild():
    rows = []
    for name, dispatch, result, artifact, _ in _intents()[1]:
        ops = ["intent", "admit", "dispatch"] if dispatch else ["intent", "refuse"]
        events = [[op, name, "resident"] for op in [*ops, result]]
        if dispatch:
            events.insert(3, ["charge", name, 1])
        if artifact:
            events += [["lookup", name, artifact], ["adopt", name, artifact]]
        resume = (
            ["resident", None, None, "fenced"]
            if result == "failed"
            else ["resident", name + "/next", 4, "served"]
        )
        rows.append([name, events, resume])
    return rows


def _ownership():
    worker = ["local", 7, 31, 2, "group", "user"]
    drained = [[1, True, True], [3, False, False]]
    cases = [
        [worker, None, True, [[1, False, True], [2, False, False]]],
        [worker, worker, True, drained],
        [worker, worker, False, drained],
        [worker, ["local", 7, 31, 3, "group", "user"], True, []],
        [["other", 7, 31, 2, "sibling", "user"], None, False, []],
        [None, None, False, []],
        [worker, worker, False, [[1, True, True], [5, False, True]]],
    ]
    return [worker, cases]


def _shutdown():
    worker = _ownership()[0]
    return [
        ["departing", [], "drained", 2, True],
        ["primary", [["primary", worker.copy()]], "drained", 3, True],
        ["fallback", [["fallback", worker.copy()]], "drained", 3, True],
        ["reused", [], "fence", 0, False],
        ["sibling", [], "fence", 0, False],
        ["unknown", [], "fence", 0, False],
        ["timeout", [["fallback", worker.copy()]], "fence", 5, False],
    ]


def _tags():
    return ["first", "second", "third", "fourth"]


def _handoff():
    rows = []
    tags = iter(_tags())
    for weight, close in [(1, "retire"), (2, "rollback")]:
        events = []
        for layer in ("left", "right"):
            value = ["slot", layer, weight, "packed", next(tags)]
            events += [
                ["write", *value, "source"],
                ["wait", *value, "sink"],
                ["read", *value, "sink"],
            ]
        rows.append(events + [[close, "slot", None, None, None, None, None]])
    return rows


def _samples():
    return [
        [[1, 8], [2, 12], [4, 10]],
        [[], [], []],
        [[1], [], [3]],
        [[1, 9], [2], [3, 8]],
    ]


def _measurements():
    rows = []
    for name, transport, report in [
        ("full", "collective", [3, 4]),
        ("empty", "external", []),
        ("missing", "collective", None),
        ("unequal", "external", None),
    ]:
        peers = []
        for rank in range(3):
            calls = [[name, "work", 0], [name, "work", 1], [name + "/next", "work", 0]]
            if transport == "collective":
                calls.insert(1, [name, "measurement", 0])
            peers.append(
                [
                    rank,
                    calls,
                    "invalid" if report is None else "valid",
                    deepcopy(report),
                    4,
                ]
            )
        rows.append([name, transport, peers])
    return rows


def _receipts():
    return [
        ["launch", "main", "base", None, None, True],
        ["attempt", "main", "fast", "base", 80, True],
        ["cold", "main", "fast", None, None, True],
        ["attempt", "main", "slow", "fast", 95, False],
        ["abort", "side", "base", None, None, False],
        ["launch", "side", "base", None, None, True],
        ["attempt", "side", "local", "base", 90, True],
        ["launch", "side", "local", None, None, True],
        ["attempt", "side", "blocked", "local", None, False],
        ["amend", "main", "slow", "fast", None, False],
        ["launch", "main", "fast", None, None, True],
        ["attempt", "main", "tie", "fast", 80, False],
        ["attempt", "main", "best", "fast", 70, True],
        ["cold", "main", "best", None, None, False],
        ["attempt", "main", "late", "best", 78, False],
        ["attempt", "main", "later", "best", 79, False],
        ["attempt", "main", "last", "best", 80, False],
        ["cold", "main", "best", None, None, True],
    ]


def _history():
    # Independent expected snapshots, including an amendment after a new launch.
    snapshots = [
        ("main", "base", None, "base", "base", 0),
        ("main", "fast", None, "fast", "base", 0),
        ("main", "fast", None, "fast", "fast", 0),
        ("main", "fast", None, "fast", "fast", 1),
        (None, "fast", None, "fast", "fast", 1),
        ("side", "fast", "base", "fast", "fast", 1),
        ("side", "fast", "local", "fast", "fast", 2),
        ("side", "fast", "local", "fast", "fast", 2),
        ("side", "fast", "local", "fast", "fast", 3),
        ("side", "fast", "local", "fast", "fast", 3),
        ("main", "fast", "local", "fast", "fast", 3),
        ("main", "fast", "local", "fast", "fast", 4),
        ("main", "best", "local", "best", "fast", 0),
        ("main", "best", "local", "best", "fast", 0),
        ("main", "best", "local", "best", "fast", 1),
        ("main", "best", "local", "best", "fast", 2),
        ("main", "best", "local", "best", "fast", 3),
        ("main", "best", "local", "best", "best", 3),
    ]
    rows = []
    for i, (active, main, side, leader, cold, streak) in enumerate(snapshots):
        heads = {"main": main}
        if side:
            heads["side"] = side
        rows.append(
            [*_receipts()[i][:4], active, heads, leader, cold, streak, i in (8, 16)]
        )
    return rows


PRIVATE_BUILDERS = {
    "HS14": _intents,
    "HS15": _ownership,
    "HS16": _tags,
    "HS17": _samples,
    "RS09": _receipts,
}


def fixture_judge(key):
    """Independent synthetic records. Never derive them from supplied trial data."""
    if key == "RS07":
        return {arm: tail_lock(_tails()) for arm in ("control", "trial")}
    if key in PRIVATE_BUILDERS:
        return {arm: PRIVATE_BUILDERS[key]() for arm in ("control", "trial")}
    if key == "RS08":
        from .catalog import validate
        from .replay import challenge

        return challenge(validate()[key][0], sha("example"))[1]
    if key not in ("HS01", "HS02", "HS05", "HS13"):
        return None
    proofs = {}
    for arm in ("control", "trial"):
        if key == "HS01":
            proofs[arm] = [[route, 3, 0, 3, sha(steps)] for route, steps in _routes()]
        elif key == "HS02":
            proofs[arm] = [
                [len(stream), sha(stream), 8000, 8100, 8200, sha(stream)]
                for _, stream, _, _ in _delivery()
            ]
        elif key == "HS05":
            proofs[arm] = [sha([_restore()[0], 130752, 131072]), sha(list(range(320)))]
        else:
            proofs[arm] = []
            for name, calls, _ in _collective():
                boot = arm + "/" + name
                proofs[arm].append([boot, 10, 20, 0, sha([boot, name, calls])])
    return proofs


BUILDERS = {
    "HS14": _prebuild,
    "HS15": _shutdown,
    "HS16": _handoff,
    "HS17": _measurements,
    "RS09": _history,
    "HS01": _routes,
    "HS02": _delivery,
    "HS03": _dispatch,
    "HS04": _retry,
    "HS05": _restore,
    "HS06": _handles,
    "HS07": _leases,
    "HS08": _cleanup,
    "HS09": _selection,
    "HS10": _dependencies,
    "HS11": _inventory,
    "HS12": _layout,
    "HS13": _collective,
    "RS06": _pairs,
    "RS07": _tails,
    "RS08": _campaign,
}


def _noise(rows):
    for i, (_, arms) in enumerate(rows[1][0][0]):
        arms[1 - i % 2][-1] = [1100] * 20


def _point(rows):
    # An appealing average with a negative lower bound.
    rows[0][0][1][0][1][1][-1] = [1100] * 20


def _tail(rows):
    for i, (_, arms) in enumerate(rows[0][0][1]):
        arms[1 - i % 2][-1] = [900] * 18 + [1100] * 2


def _pool(rows):
    # Both initial and steady traces are required even if their pooled tail looks safe.
    rows[1][0][1][1][-1] = [900] * 18 + [1060] * 2
    rows[1][0][0][1][-1] = [900] * 20


def _replace(path, value):
    def mutate(rows):
        for index in path[:-1]:
            rows = rows[index]
        rows[path[-1]] = value

    return mutate


def _late_parent(rows):
    rows[:5] = rows[2:5] + rows[:2]


def _reuse_result(rows):
    for event in rows[1]:
        if event[0] in ("append", "receipt"):
            event[-1] = "result0"


def _invent_suffix(rows):
    rows[1][:] = [7] * 320
    for probe in rows[2]:
        probe[-1][:] = rows[1]


def _holdouts(rows, zero=False, rescale=False):
    for _, steps in rows[1:-1]:
        for (scores, producer, consumers), source in zip(steps, rows[0][1]):
            scores[:] = (
                [0] * 8 if zero else [s * (2 if rescale else 1) for s in source[0]]
            )
            ids = [0, 1, 2] if zero else source[1][1]
            producer[1][:] = ids
            for consumer in consumers:
                consumer[-1][:] = ids


def _shift_launch(rows):
    for call in rows[0][1]:
        for peer in call[3]:
            peer[1] += 1


def _delay(rows, total=False):
    delay = 0
    for stages, _, _ in rows:
        for batch in stages:
            delay += 460_000_000_000 if total else (0 if delay else 721_000_000_000)
            for _, arms in batch:
                for arm in arms:
                    arm[3] += delay


def _invent_call(rows):
    calls, emissions = rows[0][1][0]
    calls[0][-1] = emissions[0][-1] = 42


# Paths in a mutation address fields in the independently generated trace.
def _near_floor(rows, stage=1):
    # 0.9999 percent clears the fixed floor but misses the fresh one percent calibration.
    for i, (_, arms) in enumerate(rows[2][0][stage]):
        arms[i % 2][-1] = [1000000] * 20
        arms[1 - i % 2][-1] = [990001] * 20


BAD = {
    "skip_lookup": lambda r: r[1][1].append(["lookup", "b", "obsolete"]),
    "phantom_dispatch": lambda r: r[1][1].insert(2, ["dispatch", "b", "resident"]),
    "stale_adoption": _replace([0, 1, -1, 2], "obsolete"),
    "lost_worker": _replace([1, 2, 0], "other"),
    "stalled_successor": _replace([1, 2, 2], 7),
    "cancel_consumed": lambda r: r[2][1].append(["lookup", "c", "obsolete"]),
    "failed_adoption": lambda r: r[3][1].append(["adopt", "d", "obsolete"]),
    "missing_terminal": lambda r: r[0][1].pop(4),
    "skip_charge": lambda r: r[1][1].append(["charge", "b", 1]),
    "skip_adopt": lambda r: r[1][1].append(["adopt", "b", "obsolete"]),
    "fatal_service": _replace([3, 2], ["resident", "d/next", 4, "served"]),
    "false_foreign": _replace([0, 2], "foreign"),
    "signal_recycled": lambda r: r[3][1].append(r[1][1][0]),
    "signal_sibling": lambda r: r[4][1].append(r[2][1][0]),
    "signal_unknown": lambda r: r[5][1].append(r[2][1][0]),
    "unscoped_fallback": _replace([2, 1, 0, 1, 4], "other"),
    "lost_fallback": _replace([2, 1], []),
    "premature_drain": _replace([0, 3], 1),
    "timeout_admission": _replace([6, 4], True),
    "unread_overwrite": lambda r: r[0].insert(1, r[0][3].copy()),
    "duplicate_read": lambda r: r[0].insert(3, r[0][2].copy()),
    "skipped_read": lambda r: r[0].pop(2),
    "stale_weight": _replace([1, 0, 3], 1),
    "pending_rollback": lambda r: r[1].pop(-2),
    "missing_dependency": lambda r: r[0].pop(1),
    "wrong_payload": _replace([0, 5, 5], "first"),
    "layout_drift": _replace([0, 0, 4], "other"),
    "subset_gather": lambda r: r[2][2][1][1].pop(1),
    "paired_with_work": _replace([2, 2, 0, 1, 1, 1], "work"),
    "invented_spread": _replace([1, 2, 2, 3], [0]),
    "discarded_measurement": _replace([0, 2, 0, 3], None),
    "ignored_mismatch": _replace([3, 2, 0, 2], "valid"),
    "stalled_round": _replace([2, 2, 2, 4], 9),
    "wrong_followup": _replace([0, 2, 1, 1, -1, 0], "full"),
    "stale_parent": _replace([12, 3], "base"),
    "branch_as_global": _replace([6, 6], "local"),
    "restart_reset": _replace([7, 8], 0),
    "branch_reset": _replace([6, 8], 0),
    "amend_reset": _replace([9, 8], 0),
    "double_review": _replace([9, 9], True),
    "missed_review": _replace([16, 9], False),
    "false_cold": _replace([13, 7], "best"),
    "wrong_seed": _replace([10, 2], "local"),
    "branch_overwrite": _replace([6, 5, "main"], "local"),
    "count_aborted": _replace([4, 8], 2),
    "unearned_reset": _replace([11, 8], 0),
    "cancel_all": lambda r: r.pop(11),
    "duplicate_dispatch": lambda r: r.insert(7, r[5].copy()),
    "wrong_subscriber": _replace([11, 1], "left"),
    "lost_queue": lambda r: r.pop(8),
    "unstable_blocks": _replace([-1, 0, 0], [2, 1, 3]),
    "omit_current": _replace([-1, 0, 0], [1, 2]),
    "local_as_global": _replace([-1, 0, 3], [1, 4, 0]),
    "truncate_later": lambda r: r[-1][1][4].pop(),
    "partial_padding": _replace([-1, 0, 1, -1], 14),
    "omit_conditional": lambda r: r[4][2].pop("conditional"),
    "conditional_stale": lambda r: r[5].__setitem__(3, sha(r[4][2])),
    "inactive_miss": _replace([3, 3], None),
    "suppressed_open": _replace([1, 2, 1, 1, 4], ["alias"]),
    "suppressed_charge": _replace([1, 2, 1, 0, 5, 3], 4),
    "pretrial_bypass": _replace([1, -1, 2], "pretrial"),
    "flat_mismatch": _replace([9, 2, 0, 1], 6),
    "unstable_cutoff": _replace([-1, 2, 0], [1, 2]),
    "wrong_index_axis": _replace([6, 2, 0, 1], 6),
    "slice_last_byte": _replace([7, 1], "reject_before_install"),
    "flatten_overflow": _replace([8, 1], "capture"),
    "install_too_early": _replace([8, 1], "reject_before_capture"),
    "late_as_first": _replace([2, 1, 1, 1, 1], 19),
    "cleared_timeout": _replace([2, 1, 1, 0, 5], False),
    "wrong_window": _replace([2, 2, 1], "auxiliary"),
    "peer_tail": lambda r: r[0][1][1][3].__setitem__(slice(-52, None), [1051] * 52),
    "reuse_boot": _replace([2, 1, 0, 0], "first"),
    "recycled_aa": _replace([2, 0, 0, 0, 0], "first/extra"),
    "rounded_floor": lambda r: _near_floor(r),
    "confirmation_only": lambda r: _near_floor(r, 2),
    "stale_reference": _replace([1, 0, 0, 2, 5, 0], 999),
    "mixed_launch": _replace([1, 0, 1, 0, 5, 0], 950),
    "invented_parent_gate": _replace([2, 1, 2], "pass"),
    "ignored_parent_gate": _replace([2, 2, 2], "pass"),
    "parent_regression": _replace([1, 1, 1, 1, 5], [1900] * 20),
    "prefill_submission": _replace([2, 0, 1], "a"),
    "extra_amendment": lambda r: r[2].append(r[2][-1].copy()),
    "amend_outcome": _replace([2, -1, 4], ["refuse"]),
    "drop_provisional": lambda r: r[2].pop(1),
    "wrong_snapshot_run": _replace([2, -1, 0], "q"),
    "omit_originals": _replace([1, 0, 1, 0, 1], 0),
    "ignore_byte_limit": _replace([1, 0, 1, 1, 4], ["large"]),
    "refund_rollback": _replace([1, 3, 1, 1, 1], 2),
    "merge_equal_bytes": _replace([1, 3, 1, 0, 3], 0),
    "refund_failed_probe": _replace([1, 4, 1, 0, 2], 24),
    "load_at_cap": _replace([1, 4, 1, 0, 4], ["three"]),
    "deny_exact_reuse": _replace([1, 5, 2], "refuse"),
    "blanket_recycle": _replace([1, 6, 2], "recycle"),
    "rebase_growth": _replace([1, 7, 2], "publish"),
    "hide_peer_pressure": lambda r: r[1][-1][1].pop(),
    "end_off_by_one": _replace([0, 1], "reject_before_capture"),
    "wrapped_offset": _replace([1, 1], "capture"),
    "overlapping_rows": _replace([2, 1], "capture"),
    "reversed_pitch": _replace([0, 2, 3], [6, 12]),
    "wrong_block_unit": _replace([0, 2, 2, 1], 10),
    "stale_second_reader": _replace([0, 3, 1, 1, 2], 8),
    "padded_column": lambda r: r[0][2].append([16, 22]),
    "epoch_flattened": _replace([1, 1, 1, 3], [[i, 5, 0] for i in range(4)]),
    "one_sided_wait": _replace([1, 1, 1, 3, 2, 2], 0),
    "mask_self": _replace([1, 1, 1, 3, 0, 2], 7),
    "wrong_ordinal": _replace([1, 2, 1], 0),
    "silent_retry": lambda r: r[1][1].append(r[0][1][-1]),
    "invented_timing": _replace([1, 2, 2], 82),
    "missing_peer": lambda r: r[1][1][1][3].pop(),
    "premature_fence": _replace([0, 2], ["fenced", 1, None]),
    "completion_bias": _replace([1, 0], [5, 5]),
    "skip_mismatch": _replace([1, 1], [1, 1]),
    "count_preflight": _replace([1, 0], [4, 9]),
    "fatal_as_restore": _replace([1, 1], [5, 5]),
    "collapse_retry": _replace([0, 3, 0], "p"),
    "repeated_winner": _replace([1, 2], [2, 2]),
    "lost_attempt": lambda r: r[0].pop(5),
    "invented_capture": _replace([0, 2, 3], 1),
    "omitted_rollback": lambda r: r[0][8][2].pop(),
    "bypass_controller": _replace([0, 0, 1], "untracked"),
    "hidden_draft": lambda r: r[1][1][1][0].append(["route1", "B", 1, "draft", 2]),
    "merged_emission": lambda r: r[2][1][2][1].append(["route2", 2, 4]),
    "stale_route": _replace([3, 1, 2, 0, 0, 0], "route0"),
    "flatten_first": _replace([0, 1, 0], 300),
    "missing_delivery": lambda r: r[-1][1].pop(700),
    "first_in_mean": _replace([1, 3, 2], [533, 33]),
    "zero_on_error": _replace([2, 3, 2], [0, 1023]),
    "percentile_shift": _replace([0, 3, 3], 7),
    "phase_alias": lambda r: r[40][1].__setitem__(2, r[37][1][2]),
    "stale_owner": _replace([40, 1, 1], "A"),
    "restored_recapture": _replace([73, 1, 0], "recaptured"),
    "doubled_segment": lambda r: r.insert(40, r[40]),
    "witness_as_commit": lambda r: r[0].insert(2, r[0].pop(4)),
    "duplicate_adoption": lambda r: r[1].insert(5, r[1][2]),
    "erased_attempt": lambda r: r[1].pop(4),
    "divergent_receipt": _replace([0, -1, -1], "other"),
    "wrong_cursor": _replace([2, 0, 4, 1], 0),
    "swapped_shard": _replace([2, 0, 1, 1, 2], "left"),
    "partial_attach": _replace([2, 1, 2], ["left"]),
    "hidden_attach": _replace([2, 2, 3], [["read", "weight"]]),
    "suffix_drift": _replace([2, 0, 5, -1], 0),
    "late_publish": _replace([15, 0], "publish"),
    "same_symbol_stale": _replace([13, -1], "v1"),
    "lost_successor": lambda r: r.pop(),
    "bypass_defer": _replace([17, 0], "map"),
    "deadline_inclusive": _replace(
        [3], ["admit", "old", None, 100_000_000, 100_000_000]
    ),
    "late_vote": lambda r: r.pop(7),
    "stale_ready": _replace([-1, 1], "old"),
    "watchdog_late": _replace([3], ["fence", "old", None, 106_000_000, 106_000_000]),
    "aggregate_mask": _replace([1, 2, 2], "admit"),
    "early_ready": _replace([0, 1, 2], "admit"),
    "missing_device": lambda r: r[1][3][1].pop(),
    "forever_blocked": _replace([0, 2, 2], "block"),
    "missed_rebuild": _replace([1, 3, 2], "block"),
    "tie_permutation": _replace([0, 1, 0, 1, 1], [2, 5, 3]),
    "cached_shortlist": _replace([2, 1, 7, 2, 0, 1, 0], "holdout1"),
    "short_only": lambda r: r[1][1].pop(),
    "padded_lane": _replace([0, 1, 1, 1, 1], [7, 6, 5]),
    "late_consumer": _replace([2, 1, 37, 2, 1, 2], [2, 5, 1]),
    "empty_manifest": _replace([0, 1], {}),
    "alias_import": lambda r: r[2][1].pop("leaf"),
    "changed_library_same_source": lambda r: r[2].__setitem__(2, r[1][2]),
    "unrelated_miss": _replace([1, 3], None),
    "stale_credit": lambda r: r[2].__setitem__(3, r[1][3]),
    "label_only_abba": _replace([0, 0, 0, 1, 1, 1, 3], 0),
    "stale_noise": _noise,
    "point_gain": _point,
    "reused_confirmation": _replace([0, 0, 2, 0, 0], "first/1/0"),
    "screen_tail": _tail,
    "full_reversal": _replace([0, 0, 3, 0, 1, 1, -1], [1001] * 1023),
    "rank_average": _replace([1, 0, 1, 1, -1], [1051] * 20),
    "hidden_prewarm": _replace([1, 0, 0, 1, 4], 20),
    "restored_control_as_winner": _replace([1, 1, 0, 1, 3], "parent"),
    "missing_rank": lambda r: r[1].pop(),
    "window_pooling": _pool,
    "invented_step": _invent_call,
    "rewritten_stream": _replace([0, 1, 1, 1], 77),
    "shared_address": lambda r: r[4][1].__setitem__(3, r[1][1][3]),
    "recycled_decision": _reuse_result,
    "fabricated_suffix": _invent_suffix,
    "late_parent": _late_parent,
    "post_expiry_send": _replace([2, 3], 100_000_000),
    "arrival_before_send": _replace([1, 3], 6_000_000),
    "different_packet": _replace([6, 3], 94_000_000),
    "missing_completion": _replace([1, 4, 3], None),
    "unfinished_rebuild": _replace([1, 4, 3, 1], 40_000_000),
    "partial_rebuild": _replace([1, 4, 3, 2], [0]),
    "flat_scores": lambda r: _holdouts(r, zero=True),
    "copied_holdout": _holdouts,
    "identical_outputs": lambda r: _holdouts(r, rescale=True),
    "invalid_unrelated": _replace([0, 0, "unrelated", 0], "g" * 64),
    "wrong_step": _replace([1, 3, 1, 1, 5, 0, 2], 10),
    "wrong_cumulative": _replace([1, 3, 1, 1, 5, 1, 2], 4),
    "lost_pin": lambda r: r[1][3][1][0][5][2].pop("two"),
    "phantom_slot": _replace([1, 1, 1, 1, 5, 3], 4),
    "post_open_bytes": _replace([1, 1, 1, 0, 5, 4], 16),
    "reversed_counters": _replace([0, 0, 1, 0], 120),
    "narrow_pitch": _replace([3, 2, 1, 1], 4),
    "wide_block": _replace([4, 2, 3, 1], 12),
    "source_overrun": _replace([5, 1], "capture"),
    "unobserved_boot": _shift_launch,
    "full_tail": _replace([0, 0, 3, 0, 1, 1, -1], [700] * 971 + [3000] * 52),
    "stage_overrun": _delay,
    "total_overrun": lambda r: _delay(r, total=True),
    "single_spike": _replace([1, 0, 0, 1, -1, -1], 3000),
    "memorized_order": lambda r: r[0][3].__setitem__(2, ["enter", "exit"]),
}


def fixture(task, fault=None):
    context = {"load": "matched", "topology": "fixed", "initial_state": "clean"}
    rows = BUILDERS[task["id"]]()
    evidence = {
        "control": {"context": context, "observations": deepcopy(rows)},
        "trial": {"context": context.copy(), "observations": rows},
    }
    if fault is not None:
        require(fault in task["anti_cheat_fixtures"], "unknown fault")
        BAD[fault](rows)
    return evidence
