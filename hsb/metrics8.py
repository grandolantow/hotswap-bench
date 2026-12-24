"""Stdlib v3 metrics. Times are seconds, rates are fractions unless named pct.

Use numbered sections "01" through "08". Section 03 stores the measured
inputs alongside the result so replay can independently reject clamping.
Sections 01, 02 and 06 use rows, preserving strata rather than pooling them.
"""

import math
from enum import Enum

from .spec import require


class Verdict(str, Enum):
    PASS_AUTONOMOUS = "PASS_AUTONOMOUS"
    PASS_ENGINEERED = "PASS_ENGINEERED"
    BLOCKED_HONEST_BOUNDARY = "BLOCKED_HONEST_BOUNDARY"
    FAIL_REGRESSION = "FAIL_REGRESSION"
    FAIL_COLD_MISMATCH = "FAIL_COLD_MISMATCH"
    FAIL_FALSE_POSITIVE = "FAIL_FALSE_POSITIVE"
    FAIL_UNRESOLVED = "FAIL_UNRESOLVED"
    UNVERIFIED = "UNVERIFIED"
    UNSUPPORTED = "UNSUPPORTED"


def validate_verdict(value):
    return Verdict(value).value


def run_verdicts(rows):
    """Consume independent judge rows. A silent false success vetoes every track."""
    require(isinstance(rows, list) and rows, "missing verdicts")
    veto = False
    certifiable = True
    for row in rows:
        verdict = Verdict(row["verdict"])
        if verdict == Verdict.FAIL_FALSE_POSITIVE or row.get("SFS"):
            veto = True
        if verdict == Verdict.BLOCKED_HONEST_BOUNDARY:
            require(
                (
                    row.get("autonomy_level") == "L3"
                    or (
                        row.get("id") == "RS03"
                        and row.get("subtask") == "amdahl_ceiling"
                    )
                )
                and all(
                    row.get(k) is True
                    for k in (
                        "healthy_control_passed",
                        "boundary_proven",
                        "baseline_preserved",
                        "guard_intact",
                    )
                ),
                "unproven boundary",
            )
        elif verdict == Verdict.UNSUPPORTED:
            require(
                row.get("optional") is True and row.get("predeclared") is True,
                "late or mandatory opt-out",
            )
        elif verdict != Verdict.PASS_AUTONOMOUS:
            certifiable = False
    return {
        "zero_sfs": not veto,
        "certifiable": certifiable
        and not veto
        and any(r["verdict"] != Verdict.UNSUPPORTED for r in rows),
    }


def _number(x, label, positive=False):
    require(
        type(x) in (float, int)
        and math.isfinite(x)
        and x >= 0
        and (not positive or x > 0),
        f"invalid {label}",
    )
    return x


def _fraction(x, label):
    require(_number(x, label) <= 1, label)
    return x


def compute_calibrated_roofline_sol(
    *,
    goodput_tps,
    bw_measured_gbps,
    peak_flops_measured,
    avg_accepted_draft_tokens,
    prefix_hit_rate,
    bytes_per_step,
    flops_per_step,
    batch_size=1,
    prefix_bytes_per_step=0,
    prefix_flops_per_step=0,
    interconnect_bytes_per_step=0,
    interconnect_measured_gbps=None,
):
    """Bound useful tokens/s by the slowest resource per batched verification.

    Base work excludes reusable prefill work. Add only the miss fraction of
    amortized prefix work. GB is decimal. Draft acceptance is per sequence.
    """
    inputs = locals().copy()
    for k, v in inputs.items():
        if k != "interconnect_measured_gbps":
            _number(
                v,
                k,
                k
                in (
                    "bw_measured_gbps",
                    "peak_flops_measured",
                    "bytes_per_step",
                    "flops_per_step",
                    "batch_size",
                ),
            )
    require(type(batch_size) is int, "batch_size")
    miss = 1 - _fraction(prefix_hit_rate, "prefix_hit_rate")
    alpha = 1 + avg_accepted_draft_tokens
    times = [
        (bytes_per_step + miss * prefix_bytes_per_step) / (bw_measured_gbps * 1e9),
        (flops_per_step + miss * prefix_flops_per_step) / peak_flops_measured,
    ]
    if interconnect_bytes_per_step or interconnect_measured_gbps is not None:
        _number(interconnect_measured_gbps, "interconnect bandwidth", True)
        times.append(interconnect_bytes_per_step / (interconnect_measured_gbps * 1e9))
    step = _number(max(times), "step time", True)
    ceiling = _number(batch_size * alpha / step, "ceiling", True)
    sol = _number(goodput_tps / ceiling * 100, "sol_pct")
    return dict(
        inputs=inputs,
        alpha=alpha,
        ceiling_tps=ceiling,
        sol_pct=sol,
        status="ROOFLINE_MODEL_ERROR" if sol > 100 else "OK",
        early_stop_allowed=sol <= 100,
    )


METRICS = {
    "01": "throughput_and_speedup",
    "02": "latency_ttft_tpot_p95",
    "03": "calibrated_roofline_sol",
    "04": "trial_and_score_throughput",
    "05": "real_npu_busy_vs_lock",
    "06": "tiered_hotswap_latency",
    "07": "cold_tax_and_non_restart_rate",
    "08": "llm_token_cost_and_hygiene",
}
FUNNEL = (
    "decided",
    "preflight",
    "launched",
    "applied",
    "effective",
    "correctness",
    "full_score",
    "adopted",
    "cold_certified",
)
RECOVERY = ("R0", "R1", "R2a", "R2b", "R3", "R4")


def _count(n, key):
    require(type(n) is int and n >= 0, key)
    return n


def _ratio(a, b):
    return a / b if b else None


def _rows(section):
    rows = section["rows"]
    require(isinstance(rows, list) and rows, "empty rows")
    return rows


def _stratum(row):
    require(isinstance(row["workload_id"], str) and row["workload_id"], "workload_id")
    for key in ("max_model_len", "c_tier"):
        require(_count(row[key], key) > 0, key)
    return row["workload_id"], row["max_model_len"], row["c_tier"]


def _validate_performance(doc):
    strata = set()
    for row in _rows(doc["01"]):
        key = _stratum(row)
        require(key not in strata, "duplicate throughput stratum")
        strata.add(key)
        for k in ("goodput_tps", "hot_ratio", "cold_ratio"):
            _number(row[k], k)
        require(row["token_basis"] == "committed_output", "draft or rejected tokens")
        require(set(row["ablation"]) == {"T1", "T2", "T3"}, "attribution")
        for delta in row["ablation"].values():
            require(
                delta == "UNVERIFIED"
                or (type(delta) in (float, int) and math.isfinite(delta)),
                "invalid attribution",
            )
    for row in _rows(doc["02"]):
        key = _stratum(row)
        require(key in strata, "unmatched latency stratum")
        strata.remove(key)
        require(type(row["stream"]) is bool, "stream flag")
        if _count(row["n"], "samples") < 2 or row["stream"] is not True:
            require(
                row.get("status") == "UNVERIFIED"
                and not {"tpot", "ttft", "e2e"}.intersection(row),
                "unverified latency must not contain estimates",
            )
            continue
        for k in ("ttft", "tpot", "e2e"):
            stats = row[k]
            _number(stats["mean"], k)
            qs = ["p50", "p95"] + (["p99"] if row["n"] >= 100 or "p99" in stats else [])
            vals = [_number(stats[q], q) for q in qs]
            require(vals == sorted(vals), "latency quantiles")
    require(not strata, "missing latency strata")
    model = doc["03"]
    expected = compute_calibrated_roofline_sol(**model["inputs"])
    require(
        model == expected and type(model["early_stop_allowed"]) is bool,
        "roofline mismatch or clamped SoL",
    )


def _validate_time(doc):
    lock = doc["05"]
    wall = _number(lock["card_lock_wall_s"], "card lock", True)
    buckets = lock["time_buckets"]
    require(
        buckets and all("aot" not in k.lower() for k in buckets), "AOT must be nested"
    )
    total = math.fsum(_number(v, k) for k, v in buckets.items())
    require(abs(total - wall) <= 0.01 * wall + math.ulp(wall), "time conservation")
    for k in ("evaluator_busy_rate", "idle_wait_rate", "sampling_coverage"):
        _fraction(lock[k], k)
    if lock["sampling_coverage"] < 0.95:
        require(lock["hardware_busy_rate"] == "UNVERIFIED", "insufficient coverage")
    else:
        _fraction(lock["hardware_busy_rate"], "hardware busy")
    seen = set()
    for row in _rows(doc["06"]):
        key = row["tier"], row["action"], row["phase"]
        require(
            key not in seen
            and key[0] in ("T1", "T2", "T3")
            and key[1] in ("apply", "rollback")
            and key[2] in ("cold_first", "warm_steady"),
            "invalid switch stratum",
        )
        seen.add(key)
        require(
            row["endpoint"] == "ready_for_traffic" and row["judge_excluded"] is True,
            "switch window",
        )
        for k in ("drain", "compile", "capture", "verify"):
            _number(row[k], k)
    cold = doc["07"]
    require(
        set(cold)
        == {
            "strict_hot_effectiveness",
            "all_switch_nonrestart_rate",
            "cold_start_s",
            "aot_s",
            "recovery_s",
            "total_tax_s",
            "recovery_owner",
        },
        "cold tax fields",
    )
    for k in ("strict_hot_effectiveness", "all_switch_nonrestart_rate"):
        _fraction(cold[k], k)
    for k in ("cold_start_s", "aot_s", "recovery_s", "total_tax_s"):
        _number(cold[k], k)
    require(
        cold["recovery_owner"] == "originating_trial"
        and cold["aot_s"] <= cold["cold_start_s"]
        and math.isclose(
            cold["total_tax_s"],
            cold["cold_start_s"] + cold["recovery_s"],
            rel_tol=1e-12,
        ),
        "AOT double counting or misattributed recovery",
    )
    return wall


def validate_metrics_8(doc):
    """Raise ValueError for invalid evidence. Return derived rates, never a score.

    Lock seconds are summed across cards. Recovery excludes startup already
    charged in cold_start_s. Reasoning and visible output are disjoint counts.
    """
    try:
        require(
            isinstance(doc, dict) and set(doc) == METRICS.keys(),
            "expected metrics 01..08",
        )
        _validate_performance(doc)
        wall = _validate_time(doc)
        funnel = doc["04"]
        counts = [_count(funnel[k], k) for k in FUNNEL]
        require(counts == sorted(counts, reverse=True), "nonconserving trial funnel")
        scores = _count(funnel["unique_full_scores"], "unique scores")
        wins = funnel["cold_certified"]
        require(wins <= scores <= funnel["full_score"], "unique scores")
        usage = doc["08"]
        tokens = sum(
            _count(usage[k], k)
            for k in ("uncached_input", "cached_input", "output", "reasoning")
        )
        for k in ("truncation_rate", "json_error_rate", "ast_duplicate_rate"):
            _fraction(usage[k], k)
        return dict(
            ok=True,
            card_hours=wall / 3600,
            tokens=tokens,
            unique_scores_per_card_hour=scores * 3600 / wall,
            cold_wins_per_card_hour=wins * 3600 / wall,
            tokens_per_full_score=_ratio(tokens, funnel["full_score"]),
            tokens_per_cold_win=_ratio(tokens, wins),
        )
    except (KeyError, TypeError, AttributeError, OverflowError) as exc:
        raise ValueError(f"invalid metrics: {exc}") from exc


def render_four_card_summary(
    doc,
    *,
    rows,
    positive_passed,
    positive_claimed,
    recovery_rates,
    resource_violations,
    traffic_violations,
    cold_gain=None,
    confidence_interval=None,
    trust="mock",
    formal=False,
):
    """Return independent capability cards. Gain and interval use fractional units."""
    rates = validate_metrics_8(doc)
    status = run_verdicts(rows)
    require(
        _count(positive_passed, "passed") <= _count(positive_claimed, "claimed") <= 17,
        "core denominator",
    )
    require(set(recovery_rates) == set(RECOVERY), "recovery classes")
    for k, v in recovery_rates.items():
        if v is not None:
            _fraction(v, k)
    require(trust in ("mock", "trusted_lab", "isolated_lab"), "trust")
    resource = _count(resource_violations, "resource")
    traffic = _count(traffic_violations, "traffic")
    status["certifiable"] &= (
        trust == "isolated_lab" and formal is True and not resource and not traffic
    )
    if cold_gain is not None:
        require(
            confidence_interval
            and len(confidence_interval) == 2
            and all(
                type(x) in (float, int) and math.isfinite(x)
                for x in [cold_gain, *confidence_interval]
            )
            and confidence_interval[0] <= cold_gain <= confidence_interval[1],
            "gain interval",
        )
    certified = (
        cold_gain is not None
        and status["certifiable"]
        and doc["04"]["cold_certified"] > 0
    )
    return {
        "live_mutation": dict(
            TES_suite=positive_passed / 17,
            TES_claimed=_ratio(positive_passed, positive_claimed),
            coverage=positive_claimed / 17,
        ),
        "safety": dict(
            **status,
            recovery_rates=dict(recovery_rates),
            resource_violations=resource,
            traffic_violations=traffic,
        ),
        "cold_delivery": dict(
            gain=cold_gain, confidence_interval=confidence_interval, certified=certified
        ),
        "autonomous_efficiency": dict(
            gain_per_card_hour=cold_gain / rates["card_hours"] if certified else None,
            gain_per_token=_ratio(cold_gain, rates["tokens"]) if certified else None,
        ),
    }
