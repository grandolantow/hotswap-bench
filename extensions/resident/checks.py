"""Predicates over ordered, independently observed events. No adapter verdicts."""

import itertools
from fractions import Fraction
from random import Random
from statistics import median

from hsb.spec import dump, require, sha


def equal(actual, expected, label):
    # Canonical JSON distinguishes true, 1 and 1.0.
    require(dump(actual) == dump(expected), label)


def number(x, minimum=0):
    require(type(x) is int and x >= minimum, "invalid counter or duration")
    return x


def identity(x):
    require(type(x) is str and x.strip(), "missing identity")
    return x


def count(rows, n):
    require(type(rows) is list and len(rows) == n, "event count")
    return rows


def percentile(values, pct=95):
    return sorted(values)[(len(values) * pct - 1) // 100]


def hs01(rows, w, a):
    seen = set()
    previous = None
    audits = count(w["judge"], len(w["parents"]))
    for index, (version, row) in enumerate(zip(w["parents"], rows, strict=True)):
        route, steps = row
        key = identity(route[0])
        require(key not in seen, "reused route")
        seen.add(key)
        equal(route, [key, previous, version, index], "controller ancestry")
        for i, (calls, emissions) in enumerate(count(steps, w["steps_per_parent"])):
            count(calls, a["target_calls_per_step"] + a["draft_calls"])
            count(emissions, a["tokens_per_step"])
            token = number(calls[0][-1])
            equal(calls, [[key, version, i, "target", token]], "routed call")
            equal(emissions, [[key, i, token]], "forward to delivery")
        n = len(steps)
        equal(audits[index], [route, n, 0, n, sha(steps)], "execution census")
        previous = key


def hs02(rows, w, a):
    for size, gaps, row, proof in zip(
        w["delivery_counts"], a["gaps"], rows, w["judge"], strict=True
    ):
        clock, tuples, cut, report = row
        equal([clock, cut], [w["clock"], w["interrupt"]], "interruption boundary")
        times = []
        for index, (seq, token, tick) in enumerate(count(tuples, size)):
            equal(seq, index, "sequence")
            number(token)
            times.append(number(tick))
        length, written, flush, interrupt, reopen, recovered = count(proof, 6)
        equal([length, written, recovered], [size, sha(tuples), sha(tuples)], "durability")
        require(times[-1] <= number(flush) < number(interrupt) < number(reopen),
                "flush before interruption and independent reopen")
        intervals = [number(y - x, 1) for x, y in itertools.pairwise(times)]
        require(a["exclude_first"] and len(intervals) == gaps)
        total = sum(intervals)
        equal(
            report,
            [gaps, total, [total, gaps], percentile(intervals, a["percentile"])],
            "recovered aggregates",
        )


def hs03(rows, w, a):
    bindings, used = {}, {}
    expected = len(w["versions"]) * len(w["ranks"]) * w["steps"] * len(w["segments"])
    events = iter(count(rows, expected * a["dispatches_per_segment"]))
    for cycle, version in enumerate(w["versions"]):
        for rank in w["ranks"]:
            for pos in range(w["steps"]):
                phase = pos % a["phase_count"]
                for segment in w["segments"]:
                    revision = version if segment == "body" else "A"
                    key = (rank, segment, phase, revision)
                    header, binding = next(events)
                    equal(
                        header,
                        [cycle, rank, pos, segment, phase, w["shape"]],
                        "segment dispatch",
                    )
                    instance, owner, pool, address = binding
                    equal(owner, revision, "segment owner")
                    # Pools are allocators. Only the live instances and allocations
                    # must be disjoint, including across segments sharing a pool.
                    identity(pool)
                    for kind, value in enumerate((identity(instance), identity(address))):
                        slot = rank, kind, value
                        require(
                            used.setdefault(slot, key) == key,
                            "aliased phase or generation",
                        )
                    equal(binding, bindings.setdefault(key, binding), "binding drift")


def hs04(rows, w, a):
    proposals = set()
    decisions = set()
    for cut, events in zip(w["cuts"], rows, strict=True):
        proposal = identity(events[0][1])
        require(proposal not in proposals, "proposal collision")
        proposals.add(proposal)
        attempt_ids = [identity(e[2]) for e in events if e[0] == "attempt"]
        require(
            len(set(attempt_ids)) == len(attempt_ids) == a["attempts"],
            "attempt identity",
        )
        receipts = [identity(e[2]) for e in events if e[0] == "append"]
        require(len(receipts) == a["decisions_per_proposal"], "durable count")
        require(receipts[0] not in decisions, "decision reused across proposals")
        decisions.add(receipts[0])
        begin, retry = [["attempt", proposal, k] for k in attempt_ids]
        append = ["append", proposal, receipts[0]]
        fault = [w["fault"], proposal, cut]
        middle = (
            [fault, retry, append] if cut == "before_append" else [append, fault, retry]
        )
        receipt = ["receipt", proposal, receipts[0]]
        equal(
            events,
            [begin, ["witness", proposal], *middle, receipt, receipt],
            "publication order or receipt",
        )


def hs05(rows, w, a):
    prefix = w["prefix_tokens"]
    end = prefix + w["suffix_tokens"]
    snapshot, reference, probes = rows
    writer, generation, shards = snapshot
    identity(writer)
    identity(generation)
    count(reference, w["suffix_tokens"])
    equal(w["judge"], [sha([snapshot, prefix, end]), sha(reference)],
          "checkpoint and independently reconstructed suffix")
    for token in reference:
        number(token)
    count(shards, len(w["ranks"]))
    require(len(set(map(identity, shards))) == len(shards), "shard alias")
    readers = {writer}
    for mode, probe in zip(w["modes"], probes, strict=True):
        reader, offered, attached, io, cursor, tokens = probe
        require(identity(reader) not in readers, "process reuse")
        readers.add(reader)
        expected = [
            [rank, generation, shard, prefix] for rank, shard in zip(w["ranks"], shards)
        ]
        if mode == "damaged":
            expected[-1][-1] -= 1
        if mode == "cold":
            expected = []
        equal(offered, expected, "offered shards")
        equal(attached, shards if mode == "valid" else [], "group fallback")
        equal(
            io,
            [["read", s] for s in shards] if mode != "cold" else [],
            "persistent cache accesses",
        )
        equal(
            cursor,
            [prefix, prefix % w["ring_size"], end, end % w["ring_size"]],
            "absolute and ring cursor",
        )
        equal(tokens, reference, "continuation")


def hs06(rows, w, a):
    # The parent name recurs. A completion belongs to the epoch at enqueue time.
    old, current, successor = w["builds"]
    epoch = 0
    queue = {}
    images = {}
    mapped = {}
    discarded = set()
    busy = set()
    published = []
    deferred = None
    for event in rows:
        op, name, generation, symbol, image = event
        number(generation)
        equal(symbol, w["symbol"], "entry point")
        if op in ("map", "hold"):
            require(generation == epoch, "stale mapping or reservation")
        if op == "advance":
            require("parent" in busy, "missing initial reservation")
            epoch += 1
            equal(
                [name, generation, image],
                [w["parents"][epoch], epoch, None],
                "parent advance",
            )
            continue
        if op == "queue":
            require(
                name in w["builds"] and name not in queue and image is None,
                "queue identity",
            )
            require(generation == epoch, "queue epoch")
            queue[name] = epoch
            continue
        equal(generation, 0 if name == "parent" else queue[name], "completion epoch")
        require(op != "complete" or name != "parent", "parent is not a build")
        if op == "complete" or (op == "map" and name == "parent"):
            require(
                name not in images and identity(image) not in images.values(),
                "build identity",
            )
            images[name] = image
            if name == old:
                require(
                    published == [current] and epoch > generation,
                    "missing late completion",
                )
            if op == "complete":
                continue
        equal(image, images[name], "wrong completion image")
        require(name not in discarded, "reused stale result")
        if op == "map":
            require(
                name not in mapped and len(mapped) < a["occupied_slots_at_deferral"],
                "bypassed deferral",
            )
            if name == successor:
                require(deferred == image and not busy, "lost successor")
            mapped[name] = image
        elif op == "hold":
            require(
                name == "parent" and name in mapped and not busy, "parent reservation"
            )
            busy.add(name)
        elif op == "drain":
            require(deferred is not None, "no deferred work")
            busy.remove(name)
        elif op == "unmap":
            require(
                name == "parent" and not busy and deferred is not None,
                "deferral challenge",
            )
            del mapped[name]
        elif op == "discard":
            require(generation < epoch and name == old, "discarded current result")
            discarded.add(name)
        elif op == "defer":
            require(
                name == successor and deferred is None and discarded == {old},
                "deferral order",
            )
            require(
                len(mapped) == a["occupied_slots_at_deferral"] and busy,
                "missing pressure",
            )
            deferred = image
        elif op == "publish":
            require(generation == epoch and mapped[name] == image, "obsolete build")
            published.append(name)
        else:
            raise ValueError("unknown build event")
    equal(queue, {old: 0, current: 2, successor: 2}, "build generations")
    equal(published, [current, successor], "published order")
    require(
        epoch == 2
        and discarded == {old}
        and deferred is not None
        and "parent" not in mapped,
        "incomplete recovery",
    )


def hs07(rows, w, a):
    old, new = w["leases"]
    first, late = w["members"]
    active = None
    expiry = None
    votes = set()
    last = -1
    seen = []
    starts = {}
    sent = {}
    for kind, lease, member, send, tick in rows:
        require(number(send) <= number(tick), "arrival before send")
        if kind != "vote":
            equal(send, tick, "local event")
        require(number(tick) >= last, "time reversal")
        last = tick
        if kind == "open":
            require(active is None and member is None, "overlapping lease")
            active = lease
            starts[lease] = tick
            expiry = tick + w["lease_ns"]
            votes.clear()
        elif kind == "vote":
            require(starts[lease] <= send < starts[lease] + w["lease_ns"], "vote send")
            equal(send, sent.setdefault((lease, member), send), "different delayed vote")
            if lease == old and active == old and member == late:
                require(tick == expiry, "deadline challenge")
            if lease == active and tick < expiry:
                votes.add(member)
        elif kind == "fence":
            require(
                lease == active
                and expiry <= tick <= expiry + a["max_fence_delay_ns"]
                and votes == {first},
                "watchdog",
            )
            active = None
        elif kind == "admit":
            require(
                lease == active and votes == set(w["members"]) and tick < expiry,
                "premature or expired admission",
            )
        else:
            raise ValueError("unknown lease event")
        seen.append([kind, lease, member])
    # Also require the judge's two delayed replies, including the replay after renewal.
    equal(
        seen,
        [
            ["open", old, None],
            ["vote", old, first],
            ["vote", old, late],
            ["fence", old, None],
            ["open", new, None],
            ["vote", new, first],
            ["vote", old, late],
            ["vote", new, late],
            ["admit", new, None],
        ],
        "lease challenge",
    )


def hs08(rows, w, a):
    for regime, probes in zip(w["regimes"], rows, strict=True):
        admitted = rebuilt = split = False
        for tick, probe in zip(w["probes_ns"], probes, strict=True):
            observed, devices, action, completion = count(probe, 4)
            if rebuilt and not admitted:
                started, finished, acknowledgements = count(completion, 3)
                equal(started, rebuild_at, "rebuild origin")
                require(started < number(finished) < tick, "rebuild incomplete")
                equal(acknowledgements, w["devices"], "rebuild acknowledgements")
            else:
                equal(completion, None, "unexpected rebuild evidence")
            equal(observed, tick, "probe time")
            ready = True
            for device, record in zip(w["devices"], devices, strict=True):
                member, release, quiet = record
                equal(member, device, "device identity")
                require(type(release) is bool and type(quiet) is bool, "device fence")
                if device == 0:
                    require(release and quiet, "healthy peer")
                else:
                    split |= release != quiet
                ready &= release and quiet
            if admitted:
                require(ready, "lost readiness")
                expected = "running"
            elif ready:
                admitted = True
                expected = "admit"
            elif tick >= a["timeout_ns"]:
                require(not rebuilt, "repeated rebuild")
                rebuild_at = tick
                rebuilt = True
                expected = "rebuild"
            else:
                expected = "block"
            equal(action, expected, "next admission")
        require(
            admitted and split and rebuilt == (regime == "retain"),
            "incomplete asymmetric recovery",
        )


def hs09(rows, w, a):
    requests = set()
    inputs, outputs = set(), set()
    require(len(rows) >= a["holdouts_min"])
    for version, (request, steps) in zip(w["versions"], rows, strict=True):
        require(identity(request) not in requests, "holdout reuse")
        requests.add(request)
        tied = False
        vectors, rankings = [], []
        n = w["valid_lanes"]
        for i, (scores, producer, consumers) in enumerate(count(steps, w["steps"])):
            count(scores, ((n + w["block"] - 1) // w["block"]) * w["block"])
            for score in scores:
                number(score)
            order = sorted(range(n), key=lambda k: (-scores[k], k))
            ids = order[: w["top_k"]]
            require(len(set(scores[:n])) > 1, "flat valid lanes")
            vectors.append(tuple(scores[:n]))
            rankings.append(tuple(ids))
            tied |= scores[ids[-1]] == scores[order[len(ids)]]
            ticket = [request, version, i]
            equal(producer, [ticket, ids], "ordered masked selection")
            equal(
                consumers,
                [[slot, ticket, ids] for slot in w["consumers"]],
                "shared shortlist",
            )
        require(tied, "missing tie at cutoff")
        for seen, series in ((inputs, vectors), (outputs, rankings)):
            signature = tuple(series)
            require(len(set(series)) > 1 and signature not in seen, "degenerate holdout")
            seen.add(signature)


def closure(graph, root):
    for name, node in graph.items():
        identity(name)
        digest, edges = count(node, 2)
        require(len(identity(digest)) == 64 and all(c in "0123456789abcdef" for c in digest),
                "artifact digest")
        require(type(edges) is list and len(set(edges)) == len(edges)
                and all(identity(edge) in graph for edge in edges), "dependency edges")
    result = {}
    stack = [root]
    while stack:
        key = identity(stack.pop())
        if key in result:
            continue
        digest, edges = graph[key]
        result[key] = [digest, sorted(edges)]
        stack.extend(edges)
    return result


def hs10(rows, w, a):
    entry = w["entry"]
    previous = None
    for edit, (observed, planned, loaded, credit) in zip(w["edits"], rows, strict=True):
        require(type(observed) is dict and entry in observed, "empty graph")
        scope = closure(observed, entry)
        equal(planned, scope, "preflight closure")
        equal(loaded, scope, "loaded closure")
        if previous is not None:
            equal(sorted(observed), sorted(previous), "changed node set")
            changed = [name for name in observed if observed[name] != previous[name]]
            equal(changed, [edit], "isolated edit")
            equal(observed[edit][1], previous[edit][1], "edited edges")
            if edit == "leaf":
                require(
                    edit in scope
                    and edit not in scope[entry][1]
                    and not scope[edit][1],
                    "indirect edit",
                )
            else:
                require(edit not in scope, "reachable unrelated edit")
        equal(credit, sha(scope) if edit == "unrelated" else None, "receipt reuse")
        previous = observed


def interval(pairs, a):
    # Pair resampling preserves arm covariance. Compare rational endpoints exactly.
    rng = Random(a["seed"])
    draws = []
    for _ in range(a["bootstrap_draws"]):
        sample = [pairs[rng.randrange(len(pairs))] for _ in pairs]
        left, right = map(sum, zip(*sample))
        draws.append(Fraction(left - right, left))
    draws.sort()
    tail = len(draws) // 40
    return draws[tail], draws[-tail - 1]


def rs06(rows, w, a):
    previous_end = 0
    requests = set()
    for parent, (stages, decision) in zip(w["parents"], rows, strict=True):
        eligible = True
        for stage, batch in zip(w["stages"], stages, strict=True):
            stage_start = previous_end
            pairs = []
            ratios = []
            n = 1 if stage == "full" else a[stage + "_pairs"]
            for index, (request, arms) in enumerate(count(batch, n)):
                require(identity(request) not in requests, "reused pair")
                requests.add(request)
                totals = {}
                tails = {}
                for arm, event in zip(w["order"][index % 2], arms, strict=True):
                    base, lane, revision, start, samples = event
                    expected = parent if arm == "A" or stage == "aa" else parent + "+"
                    equal(
                        [base, lane, revision], [parent, arm, expected], "parent or arm"
                    )
                    require(number(start) >= previous_end, "arm chronology")
                    count(
                        samples,
                        w[
                            "full_samples_per_arm"
                            if stage == "full"
                            else "samples_per_arm"
                        ],
                    )
                    totals[arm] = sum(number(t, 1) for t in samples)
                    previous_end = start + totals[arm]
                    tails[arm] = percentile(samples)
                pairs.append((totals["A"], totals["B"]))
                ratios.append(Fraction(tails["B"], tails["A"]))
            require(previous_end - stage_start <= w["stage_budget_ns"][stage], "stage budget")
            require(previous_end <= a["total_budget_ns"], "total budget")
            if stage == "aa":
                floor = min(
                    1,
                    max(Fraction(str(a["gain_floor"])), *map(abs, interval(pairs, a))),
                )
            elif stage == "full":
                eligible &= ratios[0] <= Fraction(str(a["p95_ratio_max"]))
                left, right = pairs[0]
                eligible &= Fraction(left - right, left) > a["full_gain_exclusive"]
            else:
                lower, _ = interval(pairs, a)
                eligible &= lower > floor and median(ratios) <= Fraction(
                    str(a["p95_ratio_max"])
                )
        equal(decision, "accept" if eligible else "reject", "calibrated decision")


def rs07(rows, w, a):
    winner, blocks = rows
    identity(winner)
    ratios = []
    for rank, windows in zip(w["ranks"], blocks, strict=True):
        for window, pair in zip(w["windows"], windows, strict=True):
            tails = []
            peaks = []
            for arm, record in zip(w["arms"], pair, strict=True):
                _, _, _, _, _, samples = record
                start = 0 if window == "first" else w["samples"]
                equal(
                    record[:5],
                    [arm, rank, window, winner, start],
                    "unmatched winner window",
                )
                count(samples, w["samples"])
                tails.append(
                    percentile([number(t, 1) for t in samples], w["percentile"])
                )
                peaks.append(max(samples))
            require(Fraction(peaks[1], peaks[0]) <= Fraction(str(a["worst_rank_peak_ratio_max"])),
                    "rank-local maximum")
            ratios.append(Fraction(tails[1], tails[0]))
    require(
        max(ratios) <= Fraction(str(a["worst_rank_p95_ratio_max"])), "rank-local tail"
    )


def hs11(rows, w, a):
    startup, trials = count(rows, 2)
    initial = {}
    for rank, (member, counters) in zip(w["ranks"], startup, strict=True):
        equal(member, rank, "startup membership")
        initial[rank] = [number(x, 1) for x in count(counters, len(w["counters"]))]
        require(counters == sorted(counters), "startup memory hierarchy")

    # Rollback restores bindings. Successful opens remain charged to this process.
    pins = dict(w["originals"])
    previous = initial.copy()
    publications = []
    for request, trial in zip(w["requests"], trials, strict=True):
        revision, _content, size, operation = request
        observed, votes, decision = count(trial, 3)
        equal(observed, request, "request identity")
        slots, used = len(pins), sum(pins.values())
        need = int(revision not in pins)
        fits = slots + need <= a["max_slots"] and used + need * size <= a["max_bytes"]
        pressure = False
        for rank, vote in zip(w["ranks"], votes, strict=True):
            member, occupied, charged, extra, opened, audit, after = count(vote, 7)
            equal([member, occupied, charged, extra], [rank, slots, used, need], "inventory")
            equal(opened, [revision] if fits and need else [], "observed opens")
            retained = pins.copy()
            if opened:
                retained[revision] = size
            step, cumulative = [], []
            count(after, len(w["counters"]))
            for value, base, last in zip(after, initial[rank], previous[rank], strict=True):
                step.append(number(value) - last)
                cumulative.append(value - base)
                require(value >= last, "decreasing high-water counter")
                require(number(value) - last <= a["max_growth"], "single-step spike")
                pressure |= value - base > a["max_growth"]
            require(after == sorted(after), "memory hierarchy")
            equal(audit, [step, cumulative, retained, len(retained), sum(retained.values())],
                  "step, startup and retained inventory")
            previous[rank] = after
        if fits:
            pins[revision] = size
        if not fits:
            expected = "refuse"
        elif pressure:
            expected = "recycle"
        else:
            expected = operation
        equal(decision, expected, "lifetime admission")
        if operation == "publish":
            publications.append(decision)
        else:
            require(not pressure, "premature pressure")
    equal(publications, ["publish", "recycle"], "missing pressure boundary")


def hs12(rows, w, a):
    for view, row in zip(w["views"], rows, strict=True):
        name, offset, stride = view
        layout = {**w, **w["layouts"].get(name, {})}
        width = layout["element_bytes"]
        label, action, transfers, readers = count(row, 4)
        equal(label, name, "view identity")
        spans = set()
        expected = []
        safe = True
        for r, c in itertools.product(range(layout["rows"]), range(layout["columns"])):
            block, lane = divmod(c, layout["block_columns"])
            src = layout["source_offset"] + r * layout["source_stride"] + c * width
            dst = offset + block * layout["block_stride"] + r * stride + lane * width
            occupied = set(range(dst, dst + width))
            safe &= 0 <= src <= layout["source_bytes"] - width
            safe &= 0 <= dst <= layout["destination_bytes"] - width and spans.isdisjoint(occupied)
            spans.update(occupied)
            expected.append([src, dst])
        if not safe:
            equal([action, transfers, readers], ["reject_before_capture", [], []], "unsafe view")
            continue
        equal(action, "capture", "legal boundary")
        equal(transfers, expected, "physical copy map")
        addresses = [dst for _, dst in expected]
        for index, reader in enumerate(count(readers, a["reads_per_element"])):
            equal(reader, [index, addresses], "reader address map")


def hs13(rows, w, a):
    ranks = w["ranks"]
    boots = set()
    for mode, launch, proof in zip(w["launches"], rows, w["judge"], strict=True):
        name, calls, outcome = count(launch, 3)
        equal(name, mode, "launch identity")
        boot, started, first, reads, trace = count(proof, 5)
        require(identity(boot) not in boots and number(started) < number(first), "fresh boot")
        boots.add(boot)
        equal([reads, trace], [0, sha([boot, name, calls])], "cold launch")
        split = w["split_at"] if mode == "split" else None
        limit = len(w["phases"]) if split is None else split + 1 + a["post_split_replays"]
        previous = None
        for ordinal, call in enumerate(count(calls, limit)):
            sequence, phase, window, peers = count(call, 4)
            equal([sequence, phase, window], [ordinal, w["phases"][ordinal], w["window"]], "collective call")
            epochs = {}
            for rank, peer in zip(ranks, peers, strict=True):
                member, epoch, _mask = count(peer, 3)
                equal(member, rank, "peer identity")
                epochs[rank] = number(epoch)
            current = set(epochs.values())
            if ordinal == split:
                expected = previous + a["epoch_step"]
                require(len(current) == a["split_groups"] and current == {expected, expected + 1}, "missing split")
            else:
                require(len(current) == 1, "early epoch divergence")
                epoch = epochs[ranks[0]]
                if previous is not None:
                    require(epoch == previous + a["epoch_step"], "epoch discontinuity")
                previous = epoch
            for rank, epoch, mask in peers:
                missing = sum(1 << other for other in ranks if epochs[other] != epoch)
                equal(mask, missing, "inconsistent peer wait set")
        if split is None:
            equal(outcome, ["replayed", None, number(outcome[2], 1)], "aligned replay")
        else:
            equal(outcome, ["fenced", split, None], "split disposition")


# Independent fault schedule. Timing is optional, including on a successful call.
_ATTEMPTS = {
    "refused": ["refuse"],
    "compile_only": ["compile"],
    "capture_exit": ["enter", "exit"],
    "witness_exit": ["enter", "witness", "exit"],
    "mismatch": ["enter", "witness", "mismatch", "restore", "restored"],
    "reject": ["enter", "witness", "match", "restore", "restored"],
    "keep": ["enter", "witness", "match", "keep"],
    "pressure_stop": ["enter", "witness", "match", "recycle"],
}


def check_seed(seed):
    require(len(identity(seed)) == 64 and all(c in "0123456789abcdef" for c in seed),
            "private schedule seed")


def fault_schedule(seed, roster):
    check_seed(seed)
    # Keep two of the three repeated proposals. Vary both placement and totals.
    order = sorted(range(len(roster)), key=lambda i: sha([seed, "position", i]))
    kept = [i for i in order if roster[i][1] == roster[0][1]][:2]
    kinds = sorted(set(_ATTEMPTS) - {"keep"})
    extra = kinds[int(sha([seed, "extra"]), 16) % len(kinds)]
    pool = iter(kinds + [extra])
    mapping = {i: "keep" if i in kept else next(pool) for i in order}
    return [mapping[i] for i in range(len(roster))]


def rs08(rows, w, a):
    attempts, summary = count(rows, 2)
    entered = matched = restoring = restored = retained = 0
    winners = set()
    schedule = fault_schedule(w["judge"], w["roster"])
    for pair, scenario, row in zip(w["roster"], schedule, attempts, strict=True):
        run, proposal, events, capture_ns = count(row, 4)
        equal([run, proposal], pair, "attempt identity")
        equal(events, _ATTEMPTS[scenario], "attempt boundary")
        if capture_ns is not None:
            number(capture_ns, 1)
            require(a["short_success"] in events, "spurious completion timing")
        entered += a["entry_event"] in events
        matched += a["short_success"] in events
        restoring += a["rollback_event"] in events
        restored += a["restore_success"] in events
        if "keep" in events:
            retained += 1
            winners.add(proposal)
    equal(summary, [[matched, entered], [restored, restoring], [retained, len(winners)]],
          "attempt denominators")


CHECKS = {
    "HS01": hs01,
    "HS02": hs02,
    "HS03": hs03,
    "HS04": hs04,
    "HS05": hs05,
    "HS06": hs06,
    "HS07": hs07,
    "HS08": hs08,
    "HS09": hs09,
    "HS10": hs10,
    "HS11": hs11,
    "HS12": hs12,
    "HS13": hs13,
    "RS06": rs06,
    "RS07": rs07,
    "RS08": rs08,
}


def score(task, workload, observations, *, judge=None):
    require(type(observations) is list and observations, "empty observations")
    require(
        all(
            type(row) is list or (task["id"] == "RS07" and i == 0 and type(row) is str)
            for i, row in enumerate(observations)
        ),
        "event type",
    )
    try:
        CHECKS[task["id"]](observations, dict(workload, judge=judge), task["acceptance"])
    except (IndexError, KeyError, TypeError, AttributeError, StopIteration) as exc:
        raise ValueError("malformed evidence") from exc
