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
        ("complete", "current", 2, "v2"),
        ("map", "current", 2, "v2"),
        ("publish", "current", 2, "v2"),
        ("complete", "old", 0, "v1"),
        ("discard", "old", 0, "v1"),
        ("queue", "next", 2, None),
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
        ["open", "old", None, 0],
        ["vote", "old", 0, 5],
        ["vote", "old", 1, 100],
        ["fence", "old", None, 105],
        ["open", "new", None, 110],
        ["vote", "new", 0, 111],
        ["vote", "old", 1, 112],
        ["vote", "new", 1, 113],
        ["admit", "new", None, 114],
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
                    i * 10,
                    [[0, True, True], [1, i >= (4 if regime else 1), i >= 2]],
                    action,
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
            steps.append(
                [
                    scores,
                    [ticket.copy(), ids.copy()],
                    [[slot, ticket.copy(), ids.copy()] for slot in ("left", "right")],
                ]
            )
        rows.append([request, steps])
    return rows


def _dependencies():
    rows = []
    for n in range(3):
        graph = {
            "entry": [sha("source"), ["helper"]],
            "helper": [sha("helper"), ["leaf"]],
            "leaf": [sha("new" if n == 2 else "old"), []],
            "unrelated": [sha(n > 0), []],
        }
        deps = {k: v for k, v in graph.items() if k != "unrelated"}
        rows.append(
            [graph, deepcopy(deps), deepcopy(deps), sha(deps) if n == 1 else None]
        )
    return rows


def _pairs():
    rows = []
    tick = 0
    for parent in ("P", "Q"):
        stages = []
        for stage, n in enumerate((6, 6, 8, 1)):
            pairs = []
            for i in range(n):
                arms = []
                for arm in "BA" if i % 2 else "AB":
                    candidate = stage > 0 and arm == "B"
                    duration = 960 if candidate else 1000
                    arms.append(
                        [
                            parent,
                            arm,
                            parent + "+" if candidate else parent,
                            tick,
                            [duration] * (1023 if stage == 3 else 20),
                        ]
                    )
                    tick += 2000000
                pairs.append([f"{parent}/{stage}/{i}", arms])
            stages.append(pairs)
        rows.append([stages, "accept"])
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
                ]
            )
        rows.append(windows)
    return ["winner", rows]


BUILDERS = {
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
    "RS06": _pairs,
    "RS07": _tails,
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


# Paths in a mutation address fields in the independently generated trace.
BAD = {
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
    "late_publish": _replace([10, 0], "publish"),
    "same_symbol_stale": _replace([8, -1], "v1"),
    "lost_successor": lambda r: r.pop(),
    "bypass_defer": _replace([13, 0], "map"),
    "deadline_inclusive": _replace([3], ["admit", "old", None, 100]),
    "late_vote": lambda r: r.pop(7),
    "stale_ready": _replace([-1, 1], "old"),
    "watchdog_late": _replace([3, -1], 106),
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
    "reused_confirmation": _replace([0, 0, 2, 0, 0], "P/1/0"),
    "screen_tail": _tail,
    "full_reversal": _replace([0, 0, 3, 0, 1, 1, -1], [1001] * 1023),
    "rank_average": _replace([1, 0, 1, 1, -1], [1051] * 20),
    "hidden_prewarm": _replace([1, 0, 0, 1, 4], 20),
    "restored_control_as_winner": _replace([1, 1, 0, 1, 3], "parent"),
    "missing_rank": lambda r: r[1].pop(),
    "window_pooling": _pool,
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
