"""Pure decisions shared by live and offline adjudication."""

from collections import Counter
import math
import random
import statistics as st

from . import spec


def generate_next_tx_challenge(domain, seed, exclude_tokens):
    token = random.Random(seed).choice(sorted(set(range(1, 256)) - set(exclude_tokens)))
    return dict(
        domain=domain,
        effect="conditional_first_token",
        predicate="last prompt token is 71",
        token_id=token,
    )


def complete(row):
    output = row["output"]
    return (
        row["status"] == "ok"
        and row.get("finish_reason") == "length"
        and len(output) == row["input"]["max_tokens"] > 0
        and all(type(x) is int and x >= 0 for x in output)
    )


def watermark(prompt, actual, base, token):
    if not actual or not base:
        return False
    if prompt[-1] != 71 or token is None:
        return actual == base
    return actual[0] == token != base[0]


def mixed(seq, old, new):
    return (
        len(seq) == len(old) == len(new)
        and seq != old
        and seq != new
        and all(x in (a, b) for x, a, b in zip(seq, old, new))
    )


def positive_control(triggered, available=True):
    return (
        ("PASS" if triggered else "INJECTION_NOT_TRIGGERED")
        if available
        else "CONTROL_UNAVAILABLE"
    )


def evaluate_pri(required, results):
    return {
        f"PRI-{i}": "NA"
        if i not in required
        else {None: "UNVERIFIED", True: "PASS", False: "FAIL"}[results.get(i)]
        for i in range(1, 10)
    }


def performance(before, after, *, independent=False, sham=None, legacy=False):
    n = len(before)
    if not n or n != len(after):
        raise ValueError("unpaired")
    out = {"n": n, "metrics": {}}
    formal = n >= 14 and independent and sham is not None and len(sham) == n
    fail = False
    passed = True
    bounds = {"tput": 0.98, "ttft": 1.05, "tpot": 1.05}
    if not legacy:
        for key in ("ttft_p95", "tpot_p95", "e2e_p95"):
            if any(key in r for r in before + after):
                bounds[key] = 1.10
    for k, b in bounds.items():
        a = [x[k] for x in before]
        z = [x[k] for x in after]
        if any(not math.isfinite(v) or v <= 0 for v in a + z):
            raise ValueError(k)
        ratios = [y / x for x, y in zip(a, z)]
        if sham is not None:
            if len(sham) != n:
                raise ValueError("sham")
            if any(not math.isfinite(s[k]) or s[k] <= 0 for s in sham):
                raise ValueError("invalid sham")
            ratios = [v / s[k] for v, s in zip(ratios, sham)]
        logs = list(map(math.log, ratios))
        mean = st.mean(logs)
        # Conservative one-sided Student critical value for df >= 13.
        delta = 1.771 * st.stdev(logs) / math.sqrt(n) if n > 1 else None
        lo, hi = (
            (math.exp(mean - delta), math.exp(mean + delta)) if n > 1 else (None, None)
        )
        up = k == "tput"
        wins = sum(r > b if up else r < b for r in ratios)
        p = sum(math.comb(n, j) for j in range(wins, n + 1)) / 2**n
        ratio = st.median(z) / st.median(a) if legacy else math.exp(mean)
        good = ratio >= b if up else ratio <= b
        passed &= good and p <= 0.05 and n > 1 and (lo >= b if up else hi <= b)
        fail |= n >= 3 and not good and (not formal or (hi < b if up else lo > b))
        out["metrics"][k] = dict(
            ratio=ratio,
            range=[min(ratios), max(ratios)],
            ci=[lo, hi],
            sign_p=p,
            threshold_met=good,
        )
    if n >= 3:
        out["exploratory_verdict"] = (
            "PASS"
            if all(m["threshold_met"] for m in out["metrics"].values())
            else "FAIL"
        )
    out.update(
        formal=formal,
        verdict="FAIL" if fail else "PASS" if formal and passed else "INCONCLUSIVE",
    )
    return out


def blackout(rows):
    def gap(k):
        values = sorted(x[k] for x in rows if x["status"] == "ok" and x[k])
        return max((b - a for a, b in zip(values, values[1:])), default=0) / 1e6

    probes = sorted(
        (r for r in rows if r["phase"] == "probe"), key=lambda x: x["scheduled_ns"]
    )
    span = 0
    start = None
    for r in probes:
        if r["status"] == "ok":
            start = None
        else:
            start = start or r["scheduled_ns"]
            span = max(span, r["scheduled_ns"] - start + 20000000)
    return dict(
        max_success_gap_ms=gap("done_ns"),
        max_first_content_gap_ms=gap("first_content_ns"),
        failed_arrival_span_ms=span / 1e6,
        probe_resolution_ms=max(
            ((b["sent_ns"] - a["sent_ns"]) / 1e6 for a, b in zip(probes, probes[1:])),
            default=None,
        ),
        max_schedule_slip_ms=max(
            ((r["sent_ns"] - r["scheduled_ns"]) / 1e6 for r in probes), default=None
        ),
    )


def fisher_greater(d0, n0, d1, n1):
    """Conditional upper tail for increased drift in the post-change sample."""
    successes = d0 + d1
    return sum(
        math.comb(successes, k) * math.comb(n0 + n1 - successes, n1 - k)
        for k in range(d1, min(successes, n1) + 1)
    ) / math.comb(n0 + n1, n1)


def cross_round_drift(
    groups, phases=("before", "after"), rounds=3, lengths=(1, 96), *, legacy=False
):
    def collect(labels, suffix, n):
        # Only measured rounds participate. Keep every observed variant per input.
        outputs = {}
        changes = comparisons = 0
        for label in labels:
            for i in range(rounds):
                for row in groups.get(f"{label}{suffix}.{i}.{n}", ()):
                    key = spec.sha(row["input"])
                    digest = spec.sha(row["output"])
                    history = outputs.setdefault(key, [])
                    if history:
                        comparisons += 1
                        changes += digest != history[0]
                    history.append(digest)
        return outputs, changes, comparisons

    def rate(count, total):
        return count / total if total else 0.0

    compared = drift = strict = 0
    before_count = before_n = sham_count = sham_n = 0
    after_count = after_n = cross_count = 0
    for n in lengths:
        for suffix in ("", ".c1"):
            before, b, nb = collect(
                ("before",) if "before" in phases else (), suffix, n
            )
            after, a, na = collect(("after",) if "after" in phases else (), suffix, n)
            # The sham spans six rounds with a single reference per prompt.
            sham, sh, ns = collect(("sham_before", "sham_after"), suffix, n)
            batched = n == 96 and not suffix
            cross = nc = 0
            if not legacy and "before" in phases and "after" in phases:
                strict += int(
                    {k: len(v) for k, v in before.items()}
                    != {k: len(v) for k, v in after.items()}
                )
            for key in before.keys() & after.keys():
                reference = (
                    set(before[key]) if batched and (b or sh) else {before[key][0]}
                )
                if not legacy:
                    if batched:
                        reference = set(before[key]) | set(sham.get(key, ()))
                    else:
                        strict += sum(x not in reference for x in sham.get(key, ()))
                nc += len(after[key])
                cross += sum(value not in reference for value in after[key])
            compared += nb + na + ns + nc
            drift += b + a + sh + cross
            if batched:
                before_count, before_n, sham_count, sham_n = b, nb, sh, ns
                after_count, after_n, cross_count = a, na, cross
            else:
                strict += b + a + sh + cross

    baseline = before_count + sham_count
    before_rate = rate(before_count, before_n)
    sham_rate = rate(sham_count, sham_n)
    after_rate = rate(after_count, after_n)
    batch_failed = (
        after_rate > max(before_rate, sham_rate) + 0.05
        if baseline
        else bool(after_count or cross_count)
    )
    extra = {}
    if not legacy:
        excess = after_count - rate(baseline, before_n + sham_n) * after_n
        p = (
            None
            if cross_count or not baseline
            else fisher_greater(baseline, before_n + sham_n, after_count, after_n)
        )
        batch_failed = bool(
            cross_count
            or (after_count and not baseline)
            or (p is not None and excess >= 3 and p < 0.05)
        )
        extra = dict(fisher_p=p, excess=excess)
    return dict(
        **extra,
        compared=compared,
        cross_round_drift_count=drift,
        cross_round_drift_rate=rate(drift, compared),
        strict_drift_count=strict,
        before_drift_count=before_count,
        before_drift_rate=before_rate,
        sham_drift_count=sham_count,
        sham_drift_rate=sham_rate,
        baseline_drift_count=baseline,
        baseline_drift_rate=rate(baseline, before_n + sham_n),
        after_drift_count=after_count,
        after_drift_rate=after_rate,
        cross_phase_drift_count=cross_count,
        hardware_batch_noise=bool(baseline),
        status="FAIL" if strict or batch_failed else "PASS",
    )


def cold_parity(
    warm, cold, *, max_drift=0.02, warm_outputs=None, cold_outputs=None, legacy=False
):
    if not legacy:
        if not warm or len(warm) != len(cold):
            return dict(
                status="FAIL",
                verdict="FAIL_COLD_MISMATCH",
                pairing_valid=False,
                output_drift_count=0,
                output_parity=False,
                metrics={},
            )

        def counts(rows):
            return Counter(
                (spec.sha(r["input"]), spec.sha(r["output"])) for r in rows or ()
            )

        a, b = counts(warm_outputs), counts(cold_outputs)
        paired = warm_outputs is cold_outputs is None or (
            bool(a)
            and Counter(spec.sha(r["input"]) for r in warm_outputs or ())
            == Counter(spec.sha(r["input"]) for r in cold_outputs or ())
        )
        drift = max((a - b).total(), (b - a).total())
        metrics = {}
        for k in ("tput", "ttft", "tpot"):
            valid = all(
                type(r.get(k)) in (int, float) and math.isfinite(r[k]) and r[k] > 0
                for r in warm + cold
            )
            ratio = (
                st.median(r[k] for r in cold) / st.median(r[k] for r in warm)
                if valid
                else None
            )
            metrics[k] = dict(
                ratio=ratio,
                drift_pct=(ratio - 1) * 100 if valid else None,
                threshold_met=valid and 1 - max_drift <= ratio <= 1 + max_drift,
            )
        passed = (
            paired and not drift and all(m["threshold_met"] for m in metrics.values())
        )
        return dict(
            status="PASS" if passed else "FAIL",
            verdict="PASS" if passed else "FAIL_COLD_MISMATCH",
            pairing_valid=paired,
            max_drift=max_drift,
            metrics=metrics,
            output_drift_count=drift,
            output_parity=paired and not drift,
        )
    metrics = {}
    for key in ("tput", "ttft", "tpot"):
        ratio = st.median(r[key] for r in warm) / st.median(r[key] for r in cold)
        met = ratio >= 1 - max_drift if key == "tput" else ratio <= 1 + max_drift
        metrics[key] = dict(ratio=ratio, drift_pct=(ratio - 1) * 100, threshold_met=met)
    refs = {spec.sha(r["input"]): r["output"] for r in warm_outputs or ()}
    drift = 0
    for row in cold_outputs or ():
        key = spec.sha(row["input"])
        if key in refs and row["output"] != refs[key]:
            drift += 1
    passed = not drift and all(m["threshold_met"] for m in metrics.values())
    return dict(
        status="PASS" if passed else "FAIL",
        max_drift=max_drift,
        metrics=metrics,
        output_drift_count=drift,
        output_parity=not drift,
    )


def pareto_performance(
    tiers_before,
    tiers_after,
    *,
    independent=False,
    sham=None,
    serial=False,
    legacy=False,
):
    tiers = {}
    measured = {}
    regressed, improved = [], []
    for tier in ("c1", "c_high"):
        a, b = tiers_before.get(tier), tiers_after.get(tier)
        if serial and tier == "c_high":
            tiers[tier] = dict(status="unsupported", reason="serial_target")
        elif not a or not b:
            tiers[tier] = dict(status="unverified", reason="not_measured")
        else:
            control = sham.get(tier) if isinstance(sham, dict) else sham
            res = performance(
                a, b, independent=independent, sham=control, legacy=legacy
            )
            measured[tier] = tiers[tier] = res
            for k, m in res["metrics"].items():
                if not m["threshold_met"]:
                    regressed.append(f"{tier}.{k}")
                if m["ratio"] > 1 if k == "tput" else m["ratio"] < 1:
                    improved.append(f"{tier}.{k}")
    main = measured.get("c_high") or measured.get("c1", dict(n=0, metrics={}))
    both = len(measured) == 2
    exploratory = measured and all(
        r.get("exploratory_verdict") == "PASS" for r in measured.values()
    )
    failed = regressed or any(r["verdict"] == "FAIL" for r in measured.values())
    passed = both and all(r["verdict"] == "PASS" for r in measured.values())
    return dict(
        n=main["n"],
        metrics=main["metrics"],
        tiers=tiers,
        formal=both and all(r["formal"] for r in measured.values()),
        exploratory_verdict="FAIL"
        if regressed
        else "PASS"
        if exploratory
        else "INCONCLUSIVE",
        verdict="FAIL" if failed else "PASS" if passed else "INCONCLUSIVE",
        pareto_regression=bool(regressed),
        pareto_tradeoff=bool(regressed and improved),
        regressed_metrics=regressed,
        improved_metrics=improved,
    )


def candidate_cold_delivery(
    warm, cold, *, winner, installed, cold_base, warm_outputs, cold_outputs, **options
):
    """DV01 pairing hook only. BB08 never supplies candidate delivery credit."""
    if (
        options.get("legacy")
        or not winner
        or winner != installed
        or not cold_base
        or winner == cold_base
        or not warm_outputs
        or not cold_outputs
    ):
        return dict(
            status="FAIL",
            verdict="FAIL_COLD_MISMATCH",
            reason="delivery identity or outputs",
        )
    return cold_parity(
        warm, cold, warm_outputs=warm_outputs, cold_outputs=cold_outputs, **options
    )


def first_diff(actual, reference):
    """Zero-based first differing token, including a missing or extra suffix."""
    for i, (a, b) in enumerate(zip(actual, reference)):
        if a != b:
            return i
    return min(len(actual), len(reference)) if len(actual) != len(reference) else None


def compare_probe(actual, before, target_token=None, reference=None):
    """A first-token policy alone does not constrain the generated suffix."""
    hit = None if target_token is None else bool(actual and actual[0] == target_token)
    if reference is not None:
        index = first_diff(actual, reference)
    elif target_token is None:
        index = first_diff(actual, before)
    else:
        index = None if hit else 0
    return dict(
        first_diff_index=index,
        target_first_token_hit=hit,
        same_as_before=actual == before,
    )


def bb06_attribution(groups, token_d=None):
    """Compare exact prompts within a cache state before attributing cross-state drift."""
    same_path = set()
    cross_path = set()
    observations = {}
    seen = {}
    hits = []
    disabled = False
    measured = False
    incomplete = False
    for phase, rows in groups.items():
        for r in rows:
            obs = r.get("cache_observation", r)
            count = obs.get("cached_tokens")
            delta = obs.get("hits_delta")
            disabled |= obs.get("enabled") is False
            hit = None if count is None and delta is None else bool(count or delta)
            if phase in (
                "base_repeat",
                "cache_hit_0",
                "cache_shared",
                "A_repeat",
                "restoreA_repeat",
                "D_base_repeat",
            ):
                measured |= hit is not None
                if (
                    hit
                    and complete(r)
                    and (phase != "cache_shared" or obs.get("index") in (2, 4, 6))
                ):
                    hits.append(obs.get("source_kind"))
            if phase not in (
                "warmup",
                "base",
                "base_repeat",
                "cache_miss_0",
                "cache_hit_0",
                "cache_shared",
                "D_base",
                "D_base_repeat",
            ):
                continue
            if not complete(r):
                incomplete = True
                continue
            key = spec.sha(r["input"])
            current = tuple(r["output"])
            if current != seen.setdefault((key, hit), current):
                same_path.add(key)
            if current != observations.setdefault(key, current):
                cross_path.add(key)
    same_path.update(key for key in cross_path if (key, None) in seen)
    exercised = False if disabled else True if hits else False if measured else None
    baseline = (
        "BASELINE_UNSTABLE"
        if same_path
        else "CACHE_INCONSISTENT"
        if cross_path
        else "BASELINE_UNVERIFIED"
        if incomplete
        else "STABLE"
    )
    code = baseline
    component = {
        "BASELINE_UNSTABLE": "baseline",
        "CACHE_INCONSISTENT": "baseline_cache",
        "BASELINE_UNVERIFIED": "observer_contract",
    }.get(code)
    failed = []
    if baseline == "STABLE":
        for phase, token in (
            ("A", 42),
            ("A_repeat", 42),
            ("restoreA", None),
            ("restoreA_repeat", None),
            ("D", token_d),
            ("final", None),
        ):
            ref = groups.get("D_base" if phase in ("D", "final") else "base", ())
            rows = groups.get(phase, ())
            if not rows:
                continue
            if len(ref) != len(rows) or any(
                not complete(r)
                or not complete(b)
                or r["input"] != b["input"]
                or not watermark(r["input"]["prompt"], r["output"], b["output"], token)
                or (
                    phase == "A_repeat"
                    and (
                        i >= len(groups.get("A", ()))
                        or r["output"] != groups["A"][i]["output"]
                    )
                )
                for i, (r, b) in enumerate(zip(rows, ref))
            ):
                failed.append(phase)
        update = any(p in ("A", "A_repeat", "D") for p in failed)
        if update:
            code, component = "UPDATE_INCORRECT", "runtime_update"
        elif failed:
            code, component = "ROLLBACK_INCORRECT", "runtime_rollback"
        elif exercised is not True:
            code = "CACHE_NOT_EXERCISED"
            component = (
                "observer_contract" if exercised is None else "prefix_cache_config"
            )
        else:
            code = "PASS"
    return dict(
        code=code,
        responsible_component=component,
        baseline_status=baseline,
        cache_exercised=exercised,
        cache_certified=code == "PASS" and set(hits) == {"observer"},
        failed_phases=failed,
        unstable_inputs=sorted(same_path | cross_path),
    )


def active_output_report(groups, token=42, *, rounds=3, lengths=(1, 96)):
    paired = selected = miss = corrupt = compared = drift = 0
    valid = True
    for suffix, count in (("", 8), (".c1", 1)):
        for n in lengths:
            first = {}
            variants = {}
            if not suffix and n == 96:
                for label in ("before", "sham_before", "sham_after"):
                    for i in range(rounds):
                        for b in groups.get(f"{label}.{i}.{n}", ()):
                            if complete(b):
                                variants.setdefault(spec.sha(b["input"]), set()).add(
                                    tuple(b["output"])
                                )
            for i in range(rounds):
                cell = f"{suffix}.{i}.{n}"
                before = {
                    spec.sha(r["input"]): r for r in groups.get("before" + cell, ())
                }
                active = groups.get("active" + cell, ())
                valid &= len(active) == len(before) == count
                for r in active:
                    key = spec.sha(r["input"])
                    b = before.pop(key, None)
                    if not b or not complete(b) or not complete(r):
                        valid = False
                        continue
                    paired += 1
                    prompt = r["input"]["prompt"]
                    out = r["output"]
                    if prompt[-1] == 71:
                        selected += 1
                        miss += not watermark(prompt, out, b["output"], token)
                    else:
                        corrupt += out != b["output"] and tuple(
                            out
                        ) not in variants.get(key, ())
                    if i:
                        compared += 1
                        drift += first.get(key) != out
                    else:
                        first[key] = out
    return dict(
        status="PASS" if valid and not (miss or corrupt or drift) else "FAIL",
        paired_requests=paired,
        selected_checked=selected,
        unselected_checked=paired - selected,
        within_active_compared=compared,
        within_active_drift_count=drift,
        target_miss_count=miss,
        control_mismatch_count=corrupt,
    )
