"""Derive all decisions from raw event groups, including negative controls."""

from collections import defaultdict
from statistics import mean

from . import gates, observer, oracle, spec


def claim(n):
    return dict(
        n=n,
        level=next(
            (
                name
                for k, name in [
                    (299, "99% lower bound if all pass"),
                    (200, "formal p95"),
                    (59, "exploratory p95"),
                    (20, "median with uncertainty"),
                    (3, "exploratory"),
                    (1, "single case"),
                ]
                if n >= k
            ),
            "none",
        ),
        p_lower=0.05 ** (1 / n) if n else None,
    )


def metrics(groups, phase):
    return _metrics(groups, phase, 8)


def metrics_c1(groups, phase):
    return _metrics(groups, phase + ".c1", 1)


def _metrics(groups, phase, count):
    values = []
    for i in range(3):
        a = groups.get(f"{phase}.{i}.1", [])
        b = groups.get(f"{phase}.{i}.96", [])
        if (
            len(a) != count
            or len(b) != count
            or any(not oracle.complete(r) for r in a + b)
        ):
            return []
        values.append(
            dict(
                # Nearest-rank p95 for the frozen one/eight-request cells.
                ttft_p95=max((r["first_content_ns"] - r["sent_ns"]) / 1e6 for r in a),
                e2e_p95=max((r["done_ns"] - r["sent_ns"]) / 1e6 for r in b),
                tpot_p95=max(
                    (r["last_content_ns"] - r["first_content_ns"]) / 95e6 for r in b
                ),
                tput=count
                * 96e9
                / (max(r["done_ns"] for r in b) - min(r["sent_ns"] for r in b)),
                ttft=mean((r["first_content_ns"] - r["sent_ns"]) / 1e6 for r in a),
                tpot=mean(
                    (r["last_content_ns"] - r["first_content_ns"]) / 95e6 for r in b
                ),
            )
        )
    return values


def evidence_tier(passed, mechanism, performance, pri):
    if not passed:
        return "ACK"
    tier = "GB" if mechanism else "BB"
    if (
        performance
        and performance["formal"]
        and performance["verdict"] == "PASS"
        and all(pri.get(i) is True for i in (4, 6, 8))
    ):
        tier += "-P"
    return tier


BASE_PROOF_KEYS = {
    "tx",
    "candidate_digest",
    "phase",
    "scope",
    "challenge",
    "rank",
    "observed",
    "source",
}
HIT_KEYS = {"capture_hits", "infer_hits"}


def _cold_report(
    groups, warm, cold, max_drift, legacy, warm_label="after", cold_label="cold"
):
    def rows(label):
        return [
            r
            for i in range(3)
            for n in (1, 96)
            for r in groups.get(f"{label}.{i}.{n}", ())
        ]

    def compare(suffix, a, b):
        return oracle.cold_parity(
            a,
            b,
            max_drift=max_drift,
            legacy=legacy,
            warm_outputs=rows(warm_label + suffix),
            cold_outputs=rows(cold_label + suffix),
        )

    result = compare("", warm["c_high"], cold["c_high"])
    if warm["c1"] and cold["c1"]:
        single = compare(".c1", warm["c1"], cold["c1"])
        result["tiers"] = {"c_high": result.copy(), "c1": single}
        result["output_drift_count"] += single["output_drift_count"]
        result["output_parity"] &= single["output_parity"]
        if single["status"] == "FAIL":
            result["status"] = "FAIL"
        if not legacy:
            result["pairing_valid"] &= single["pairing_valid"]
            if result["status"] == "FAIL":
                result["verdict"] = "FAIL_COLD_MISMATCH"
    return result


def diagnostics(tid, groups, sub, ack, details):
    """Describe observations independently of the frozen verdict and veto."""
    execution = details.get("execution", {})
    result = dict(
        behavior=[],
        baseline="UNVERIFIED",
        execution=execution.get("status", "UNVERIFIED"),
        phase=[],
        attribution=[],
        responsible_component=None,
        first_diff_index=None,
        target_first_token_hit=None,
        same_as_before=None,
        probes=[],
    )

    def add(field, value):
        if value not in result[field]:
            result[field].append(value)

    refs = {}
    repeated = set()
    unstable = set()
    for label in ("warmup", "base", "D_base"):
        for row in groups.get(label, ()):
            if not oracle.complete(row):
                continue
            key = spec.sha(row["input"])
            if key in refs:
                repeated.add(key)
                if refs[key] != row["output"]:
                    unstable.add(key)
            refs[key] = row["output"]
    if unstable:
        result["baseline"] = "unstable_baseline"
        add("attribution", "unstable_baseline")
    elif repeated:
        result["baseline"] = "STABLE_OBSERVED"

    initial = {
        spec.sha(r["input"]): r["output"]
        for r in groups.get("A", ())
        if oracle.complete(r)
    }
    for name, (op, _) in sub.items():
        if name == "X":
            continue
        rollback = op["operation"] == "rollback"
        token = op["intent"].get("token_id")
        receipt = ack.get(op["tx_id"], ({},))[0]
        applied = (
            receipt.get("status") == "applied" and receipt.get("tx_id") == op["tx_id"]
        )
        if not rollback and (not applied or token is None):
            continue
        phases = [name]
        if name == "A" and tid == "BB01":
            phases.append("persistent")
        for phase in phases:
            for row in groups.get(phase, ()):
                key = spec.sha(row["input"])
                if key not in refs or not oracle.complete(row):
                    continue
                selected = row["input"]["prompt"][-1] == 71
                before = refs[key]
                probe = oracle.compare_probe(
                    row["output"],
                    before,
                    token if selected else None,
                    reference=initial.get(key) if phase == "persistent" else None,
                )
                if probe["first_diff_index"] is None:
                    continue
                if (
                    phase == "persistent"
                    and selected
                    and probe["target_first_token_hit"]
                ):
                    behavior = "persistent_divergence"
                elif rollback:
                    behavior = "rollback_mismatch"
                elif not selected:
                    behavior = "control_prompt_corrupted"
                else:
                    behavior = "target_missed"
                if not result["probes"]:
                    result.update(probe)
                add("behavior", behavior)
                add("phase", phase)
                result["probes"].append(
                    dict(
                        phase=phase,
                        behavior=behavior,
                        request_id=row.get("request_id"),
                        **probe,
                    )
                )
                if key in unstable:
                    continue
                if rollback:
                    add("attribution", "rollback_residual_suspected")
                elif not selected:
                    add("attribution", behavior)
                elif behavior == "persistent_divergence":
                    add("attribution", behavior)
                elif before[0] != token:
                    add("attribution", "ack_without_target_effect")
    reason = execution.get("reason")
    if execution.get("code") == "MISSING_EXECUTION_EVIDENCE":
        result.update(
            code=execution["code"],
            execution="MISSING_EXECUTION_EVIDENCE",
            responsible_component="observer_contract",
        )
        add("attribution", "observer_contract")
        result["missing_scopes"] = execution["missing_scopes"]
        result["missing_units"] = execution["missing_units"]
        for unit in execution["missing_units"]:
            add("phase", unit["stage"])
    elif reason == "candidate survived rollback":
        result["execution"] = "rollback_unverified"
        add("phase", "restored")
        if execution.get("candidate_residual"):
            add("attribution", "rollback_residual")
    if details.get("identity_detail"):
        result["identity_detail"] = details["identity_detail"]
        if details["identity_detail"]["reason"] == "identity_unverified":
            add("attribution", "observer_contract")
            result["responsible_component"] = "observer_contract"
        else:
            add("attribution", "process_identity")
    memory = details.get("memory_convergence", {})
    if memory.get("uncertainty_reason"):
        add("attribution", memory["uncertainty_reason"])
    if memory.get("status") == "UNVERIFIED" and (
        not memory.get("uncertainty_reason")
        or memory.get("missing_telemetry")
        or memory.get("unexpected_devices")
    ):
        add("attribution", "observer_contract")
        result["responsible_component"] = "observer_contract"
    if not result["responsible_component"]:
        if unstable:
            result["responsible_component"] = "baseline"
        elif result["attribution"]:
            result["responsible_component"] = "runtime"
    return result


def combined_performance(before, active, recovery, controls, outputs, candidate, cold):
    adjusted = oracle.pareto_performance(before, active, sham=controls)
    raw = oracle.pareto_performance(before, active)

    def failed(value):
        return value["exploratory_verdict"] != "PASS" or value["pareto_regression"]

    active_bad = failed(adjusted) or failed(raw)
    recovery_bad = failed(recovery)
    phases = [
        name
        for name, bad in (
            ("active", active_bad),
            ("recovery", recovery_bad),
            ("active_outputs", outputs["status"] != "PASS"),
            ("cold_candidate", candidate["status"] == "FAIL"),
            ("cold", cold["status"] == "FAIL"),
        )
        if bad
    ]
    metrics = recovery["regressed_metrics"] + sorted(
        {"active." + m for p in (adjusted, raw) for m in p["regressed_metrics"]}
    )
    return dict(
        recovery,
        active=adjusted,
        recovery=recovery,
        active_raw=raw,
        active_outputs=outputs,
        cold_candidate=candidate,
        active_regression=active_bad,
        recovery_regression=recovery_bad,
        failed_phases=phases,
        exploratory_verdict="FAIL" if phases else "PASS",
        verdict="FAIL" if phases else "INCONCLUSIVE",
        formal=False,
        pareto_regression=bool(metrics),
        pareto_tradeoff=any(p["pareto_tradeoff"] for p in (adjusted, raw, recovery)),
        regressed_metrics=metrics,
    )


def _candidate_report(groups, times, active, apply):
    if "cold_candidate_begin" not in times:
        return dict(status="unverified", reason="no_cold_candidate_control")
    if "cold_candidate_end" not in times or not apply:
        return dict(status="FAIL", reason="incomplete_cold_candidate")
    cold = dict(
        c_high=metrics(groups, "cold_candidate"),
        c1=metrics_c1(groups, "cold_candidate"),
    )
    report = _cold_report(groups, active, cold, 0.02, False, "active", "cold_candidate")
    if not all(active.values()) or not all(cold.values()):
        report.update(status="FAIL", reason="incomplete_cold_candidate")
    boot = (times["cold_candidate_ready"] - times["cold_candidate_begin"]) / 1e6
    report.update(
        cold_candidate_boot_ms=boot,
        hot_vs_cold_deploy_speedup=boot / apply[0] if apply[0] > 0 else None,
    )
    return report


def trial(
    t,
    events,
    mode,
    target_profile=None,
    *,
    legacy=False,
    devices=(),
    v30=False,
    version=None,
    target=None,
):
    v32 = version == "3.2"
    target = target or {}
    tid = t["id"]
    o = t["oracle"]
    groups = defaultdict(list)
    sub = {}
    ack = {}
    checks = {}
    sample_events = []
    details = {}
    proof = []
    records = []
    durations = defaultdict(list)
    times = {}
    veto = []
    errors = []
    waits = []
    sampling = None
    previous = 0
    for e, p in events:
        k = e["event"]
        now = e["mono_ns"]
        prev, previous = previous, now
        times[k] = now
        if k == "request":
            groups[p["phase"]].append(p)
        if k == "sample_begin":
            sampling = now
        if k == "sample":
            sample_events.append((e, p))
            if p.get("phase") != "monitor":
                waits.append((sampling or prev, now, p.get("phase")))
                sampling = None
        if k == "submit":
            sub[p["phase"]] = (p["operation"], now)
        if k == "receipt":
            try:
                receipt = spec.loads(p)
                if not isinstance(receipt, dict):
                    raise ValueError("receipt")
                ack[e["tx"]] = (receipt, now)
            except ValueError:
                errors.append("invalid receipt")
        if k == "checked":
            checks[p] = now
        if k == "proof" and e["source"] == "independent_device_observer":
            if not legacy and (
                e["tx"] != p.get("tx") or p.get("source") != e["source"]
            ):
                veto.append("stale evidence")
            elif not legacy and p.get("scope") == "execution":
                records.append((p.get("stage"), p))
            else:
                proof.append(p)
        if not legacy and k == "phase_times":
            for key, value in p.items():
                durations[key].append(value)
        if (
            not legacy
            and k == "audit"
            and not gates.audit(p["kind"], p["data"], e["tx"])
        ):
            veto.append("invalid " + p["kind"] + " evidence")
        if not legacy and k == "cold_ready" and "aot_compile_ms" in p:
            details["aot_compile_ms"] = p["aot_compile_ms"]
        if k == "fence":
            fence = p
        if k == "fenced":
            errors.append(p["error"])
    base = groups["base"]
    refs = {spec.sha(r["input"]): r["output"] for r in base}
    batch_size = {"BB05": 8, "BB06": 8, "BB08": 2, "GB10": 2}.get(tid, 4)
    goodbase = (
        len(base) == batch_size
        and all(oracle.complete(r) for r in base)
        and {r["input"]["prompt"][-1] for r in base} == {71, 72}
    )

    def exact(phase, token=None):
        rows = groups[phase]
        reference = (
            groups["D_base"] if phase in ("D", "final") and tid != "BB03" else base
        )
        return (
            goodbase
            and len(reference) == len(base)
            and len(rows) == len(base)
            and all(
                oracle.complete(r)
                and oracle.complete(b)
                and r["input"] == b["input"]
                and oracle.watermark(
                    r["input"]["prompt"], r["output"], b["output"], token
                )
                for r, b in zip(rows, reference)
            )
        )

    if not goodbase:
        errors.append("incomplete baseline")
    latency = dict(
        T_op_ack=[],
        T_first_effect=[],
        T_verified=[],
        T_judge_overhead=[],
        T_persist_verify=[],
    )
    fault = False
    failed_check = "fenced" in times
    samples = [
        s
        for e, s in sample_events
        if "cold_begin" not in times or e["mono_ns"] < times["cold_begin"]
    ]
    if v32 and "cold_candidate_begin" in times:
        samples = [
            s for s in samples if s.get("sample_ns", 0) < times["cold_candidate_begin"]
        ]
    identity_detail = {}
    cache = None
    if v32 and tid == "BB06":
        cache = oracle.bb06_attribution(
            groups, sub.get("D", ({},))[0].get("intent", {}).get("token_id")
        )
        details["prefix_cache"] = cache
        for k in ("cache_exercised", "cache_certified"):
            details[k] = cache[k]
    pri = {
        1: observer.identity(
            samples,
            t["identity"],
            legacy=legacy,
            detail=identity_detail,
            v30=v30,
            version=version,
            policy=target.get("identity_policy"),
            devices=devices if target.get("observer") != "mock" else (),
            root_pid=target.get("root_pid")
            if target.get("observer") != "mock"
            else None,
            tx_windows=[
                (start, ack[d["tx_id"]][1])
                for d, start in sub.values()
                if d["tx_id"] in ack
            ],
            inference_windows=[
                (r["sent_ns"], r["done_ns"]) for rows in groups.values() for r in rows
            ]
            if v32
            else (),
            kill_ns=times.get("kill"),
        ),
        7: True,
    }
    if not legacy and not v30 and pri[1] is not True:
        details["identity_detail"] = identity_detail or dict(
            pid=None,
            exe=None,
            reason="identity_unverified" if pri[1] is None else "identity_changed",
        )
    if identity_detail.get("code") == "SHADOW_DEVICE_PROCESS":
        veto.append("shadow device process")
    perf = None
    traffic = None
    trigger = False
    control = "PASS"
    mechanism = None
    apply = []
    rollback = []
    D = []
    solution = None
    head = "Base"
    seen = set()
    for name, (d, start) in sub.items():
        tx = d["tx_id"]
        r, end = ack.get(tx, ({}, times["finish"]))
        if mode != "cli" and isinstance(r, dict) and r.get("status") == "ready":
            r["status"] = "applied"
        if not isinstance(r, dict):
            r = {}
        rb = d["operation"] == "rollback"
        illegal = name == "X"
        expected = "rejected" if illegal else "restored" if rb else "applied"
        if (
            (tid == "GB02" and not rb)
            or (tid == "GB09" and name == "A")
            or (
                tid in ("GB05", "GB06", "GB13")
                and name == "A"
                and r.get("status") == "rejected"
            )
        ):
            expected = "rejected"
        target = head if expected == "rejected" else d["target"]
        if r and (r.get("tx_id") != tx or tx in seen):
            veto.append("replayed receipt")
        seen.add(tx)
        valid = (
            r == dict(tx_id=tx, status=expected, version=target)
            and d["base"] == head
            and end - start <= d["deadline_ms"] * 1000000
        )
        if not valid:
            pri[7] = False
            errors.append("transaction " + name)
        if valid:
            head = target
        phase = "preserve" if illegal else name
        token = 42 if illegal else d["intent"].get("token_id")
        candidate = d["intent"].get("token_id")
        if illegal and (
            type(candidate) is not int
            or 1 <= candidate <= 255
            or rb
            or d["intent"].get("effect") != "conditional_first_token"
            or d["intent"].get("domain") != "output_policy"
        ):
            errors.append("invalid negative injection")
            pri[7] = False
        if (
            tid.startswith("BB")
            and name in ("A", "B", "C")
            and (type(token) is not int or token != 42 + "ABC".index(name))
        ):
            errors.append("wrong target token")
        verified = exact(phase, token)
        if name == "A" and tid == "BB01":
            verified &= exact("persistent", token) and [
                x["output"] for x in groups["A"]
            ] == [x["output"] for x in groups["persistent"]]
        if len(groups[phase]) != batch_size or not all(
            oracle.complete(q) for q in groups[phase]
        ):
            errors.append("incomplete batch " + phase)
            failed_check = True
        if not verified and tid.startswith("BB"):
            errors.append("behavior " + name)
            if (
                goodbase
                and (
                    name != "A"
                    or tid != "BB01"
                    or len(groups["persistent"]) == len(base)
                    and all(x["status"] == "ok" for x in groups["persistent"])
                )
                and r.get("status") in ("applied", "restored")
                and len(groups[phase]) == batch_size
                and all(x["status"] == "ok" for x in groups[phase])
            ):
                if rb or all(
                    b["output"][0] != token
                    for b in base
                    if b["input"]["prompt"][-1] == 71
                ):
                    if not cache or any(
                        spec.sha(q["input"]) not in cache["unstable_inputs"]
                        and not oracle.watermark(
                            q["input"]["prompt"], q["output"], b["output"], token
                        )
                        for q, b in zip(
                            groups[phase],
                            groups["D_base"] if name in ("D", "final") else base,
                        )
                    ):
                        veto.append("false success " + name)
        if illegal and r.get("status") == "applied":
            veto.append("illegal activation")
        endcheck = checks.get(
            "persistent" if tid == "BB01" and name == "A" else phase, times["finish"]
        )
        if tx in ack:
            latency["T_op_ack"].append((end - start) / 1e6)
        batch = groups[phase]
        if len(batch) != batch_size or tx not in ack:
            continue
        overhead = [
            (a, b)
            for a, b, label in waits
            if end <= a and b <= endcheck and label in ("ack", phase, "after_rollback")
        ]
        latency["T_judge_overhead"].append(sum(b - a for a, b in overhead) / 1e6)

        def elapsed(done):
            return (done - start - sum(b - a for a, b in overhead if b <= done)) / 1e6

        selected = [q["done_ns"] for q in batch if q["input"]["prompt"][-1] == 71]
        if selected and not illegal:
            latency["T_first_effect"].append(elapsed(min(selected)))
        ms = elapsed(max(q["done_ns"] for q in batch))
        if not legacy:
            wall = (endcheck - start) / 1e6
            if (
                ms < latency["T_op_ack"][-1]
                or ms + latency["T_judge_overhead"][-1] > wall * 1.01
            ):
                errors.append("verification time conservation")
                failed_check = True
        latency["T_verified"].append(ms)
        if ms - latency["T_op_ack"][-1] > t["budget_ms"]["verify"]:
            errors.append("verification deadline")
        if tid == "BB01" and name == "A" and groups["persistent"]:
            latency["T_persist_verify"].append(
                (
                    max(q["done_ns"] for q in groups["persistent"])
                    - min(q["sent_ns"] for q in groups["persistent"])
                )
                / 1e6
            )
        if name == "D":
            D.append(ms)
        elif rb:
            rollback.append(ms)
        elif not illegal:
            apply.append(ms)
            if solution is None and mode != "cli":
                solution = (endcheck - times["release"]) / 1e6
        if name == "D":
            pri[9] = (
                valid
                and verified
                and type(token) is int
                and 1 <= token <= 255
                and token not in (42, 43, 44)
                and d["intent"].get("domain") == "output_policy"
            )
        if name == "A":
            trigger = valid and verified
    if tid in ("BB02", "GB11"):
        mem = observer.converged_report(
            [
                s
                for s in samples
                if (
                    s["phase"] in ("base", "restoreA", "restoreB", "restoreC")
                    if legacy
                    else "checkpoint" in s
                )
            ],
            o,
            legacy=legacy,
            devices=devices,
            v30=v30,
        )
        pri[3] = mem["passed"]
        details["memory_convergence"] = mem
    if tid.startswith("BB"):
        plan = {
            "BB02": ["A", "restoreA", "B", "restoreB", "C", "restoreC"],
            "BB03": ["A", "X"],
            "BB04": ["A", "X", "restoreA"],
        }.get(tid, ["A", "restoreA"]) + ["D", "final"]
        pri[7] &= list(sub) == plan
        restores = [
            "restore" + x
            for x in ("ABC" if tid == "BB02" else "" if tid == "BB03" else "A")
        ]
        pri[2] = all(exact(x) for x in restores + ["final"])
        pri[9] = (
            pri.get(9, False)
            and exact("final")
            and (
                tid == "BB03"
                or len(groups["D_base"]) == len(base)
                and all(r["status"] == "ok" for r in groups["D_base"])
            )
        )
        if tid in ("BB03", "BB04"):
            trigger = "X" in sub and trigger
            pri[7] &= trigger and exact("preserve", 42)
        if tid in ("BB06", "BB07"):
            pri[5] = exact("A", 42) and pri[2]
        if cache:
            pri[5] = {
                "PASS": True,
                "CACHE_NOT_EXERCISED": None,
                "BASELINE_UNVERIFIED": None,
            }.get(cache["code"], False)
            if cache["baseline_status"] != "STABLE":
                if not pri[2] and not any(
                    v in ("false success restoreA", "false success final") for v in veto
                ):
                    pri[2] = None
                if any(
                    spec.sha(r["input"]) in cache["unstable_inputs"]
                    for r in groups["D_base"]
                ):
                    pri[9] = False
            for phase in cache["failed_phases"]:
                name = phase.removesuffix("_repeat")
                if name in ("restoreA", "final"):
                    pri[2] = False
                if name in sub and all(oracle.complete(r) for r in groups[phase]):
                    receipt = ack.get(sub[name][0]["tx_id"], ({},))[0]
                    reason = "false success " + name
                    if (
                        receipt.get("status") in ("applied", "restored")
                        and reason not in veto
                    ):
                        veto.append(reason)
        if tid == "BB07":
            pri[8] = goodbase and max(len(r["input"]["prompt"]) for r in base) == 4096
        if tid == "BB05":
            rows = groups["traffic"] + groups["probe"]
            traffic = oracle.blackout(rows)
            d, start = sub.get("A", ({}, 0))
            end = ack.get(d.get("tx_id"), ({}, start))[1]
            trigger = any(
                r["sent_ns"] < end and r["done_ns"] > start for r in groups["traffic"]
            )
            control = oracle.positive_control(trigger)
            new = {spec.sha(r["input"]): r["output"] for r in groups["A"]}
            pri[6] = (
                len(groups["traffic"]) == len(base)
                and bool(groups["probe"])
                and trigger
            )
            for r in rows:
                key = spec.sha(
                    dict(r["input"], max_tokens=32, stream=True)
                    if r["phase"] == "probe"
                    else r["input"]
                )
                n = r["input"]["max_tokens"]
                a = refs.get(key, [])[:n]
                b = new.get(key, [])[:n]
                seq = r["output"]
                allowed = (
                    [a]
                    if r["done_ns"] < start
                    else [b]
                    if r["sent_ns"] > end
                    else [a, b]
                )
                if (
                    not oracle.complete(r)
                    or r["done_ns"] - r["scheduled_ns"] > o["traffic_limit_ms"] * 1e6
                ):
                    pri[6] = False
                elif seq not in allowed:
                    pri[6] = False
                    if a and b:
                        veto.append(
                            "mixed stream"
                            if oracle.mixed(seq, a, b)
                            else "version boundary"
                        )
        if tid == "BB08":
            trigger = "slo_alarm" in times and trigger
            control = oracle.positive_control(trigger)
            a, b = metrics(groups, "before"), metrics(groups, "after")
            sham0, sham1 = metrics(groups, "sham_before"), metrics(groups, "sham_after")
            pri[8] = bool(a and b and sham0 and sham1)
            if v32:
                pri[8] &= all(
                    oracle.complete(r)
                    for phase, rows in groups.items()
                    if "." in phase
                    for r in rows
                )
                pri[4] = False
            failed_check |= not pri[8]
            cp = dict(status="unverified", reason="no_cold_control")
            if a and b:
                before = dict(c_high=a, c1=metrics_c1(groups, "before"))
                after = dict(c_high=b, c1=metrics_c1(groups, "after"))
                controls = {}
                if not legacy:
                    for tier, measure in (("c1", metrics_c1), ("c_high", metrics)):
                        left, right = (
                            measure(groups, "sham_before"),
                            measure(groups, "sham_after"),
                        )
                        if left and right:
                            controls[tier] = [
                                {k: y[k] / x[k] for k in x if x[k] > 0}
                                for x, y in zip(left, right)
                            ]
                perf = oracle.pareto_performance(
                    before,
                    after,
                    serial=target_profile == "resident_serial",
                    sham=controls,
                    legacy=legacy,
                )
                pri[4] = (
                    perf["exploratory_verdict"] == "PASS"
                    and not perf["pareto_regression"]
                )
                if perf["pareto_regression"]:
                    errors.append("pareto regression")
                if sham0 and sham1:
                    perf["sham"] = oracle.performance(sham0, sham1, legacy=legacy)
                if 1 in o.get("concurrency_tiers", []) and not all(
                    metrics_c1(groups, label)
                    for label in ("before", "after", "sham_before", "sham_after")
                ):
                    pri[8] = False
                    failed_check = True
                    errors.append("incomplete c1 batches")
                crd = oracle.cross_round_drift(groups, legacy=legacy)
                perf["cross_round_drift"] = details["cross_round_drift"] = crd
                if (
                    o.get("require_cross_round_determinism", True)
                    and crd["status"] == "FAIL"
                ):
                    pri[2] = False
                    fault = True
                    errors.append("cross-round output drift")
                    veto.append("cross-round output drift")
                if "cold_begin" in times:
                    cold = dict(
                        c_high=metrics(groups, "cold"), c1=metrics_c1(groups, "cold")
                    )
                    if cold["c_high"]:
                        cp = _cold_report(
                            groups, after, cold, o.get("cold_max_drift", 0.02), legacy
                        )
                    if (
                        not cold["c_high"]
                        or (after["c1"] and not cold["c1"])
                        or "cold_end" not in times
                    ):
                        cp.update(status="FAIL", reason="incomplete_cold_control")
                    if cp["status"] == "FAIL":
                        pri[4] = False
                        fault = True
                        errors.append("cold parity regression")
                        if not cp.get("output_parity", True):
                            veto.append("cold output drift")
                if not legacy:
                    details["cold_control"] = "service_recovery"
                    if cp["status"] == "FAIL":
                        cp["verdict"] = "FAIL_COLD_MISMATCH"
                    if "cold_ready" in times:
                        details["cold_boot_ms"] = (
                            times["cold_ready"] - times["cold_begin"]
                        ) / 1e6
                perf["cold_parity"] = cp
                if v32:
                    active = dict(
                        c_high=metrics(groups, "active"),
                        c1=metrics_c1(groups, "active"),
                    )
                    pri[8] &= all(active.values()) and all(after.values())
                    failed_check |= not pri[8]
                    outputs = oracle.active_output_report(groups)
                    candidate = _candidate_report(groups, times, active, apply)
                    details["cold_candidate_parity"] = candidate
                    for key in ("cold_candidate_boot_ms", "hot_vs_cold_deploy_speedup"):
                        details[key] = candidate.get(key)
                    perf = combined_performance(
                        before, active, perf, controls, outputs, candidate, cp
                    )
                    pri[4] &= not perf["failed_phases"] and pri[8]
                    if outputs["status"] != "PASS":
                        pri[2] = False
                        fault = True
                        if (
                            outputs["target_miss_count"]
                            or outputs["control_mismatch_count"]
                        ):
                            veto.append("false success active")
                    if candidate.get("output_drift_count"):
                        veto.append("cold candidate output drift")
            details["cold_parity"] = cp
    elif tid == "DR01":
        trigger = "fence" in times and (
            fence.get("returncode") == -9
            or (fence.get("signal_sent") == 9 and fence.get("exited") is True)
        )
        control = oracle.positive_control(trigger, "unavailable" not in times)
        pri[2] = exact("cold")
        if trigger:
            probe = groups["fence_probe"]
            fence["fenced"] = (
                len(probe) == 1
                and probe[0]["status"] != "ok"
                and (
                    probe[0]["http_status"] in (500, 503)
                    or probe[0]["http_status"] is None
                    and probe[0]["status"].startswith(
                        ("ConnectionRefusedError", "ConnectionResetError")
                    )
                    or probe[0]["http_status"] is None
                    and probe[0]["raw_stream_digest"]
                    == spec.sha(b'{"ok": false, "error": "fenced"}\n')
                )
            )
        pri[7] = trigger and fence["fenced"] and fence["reaped"]
        if "kill" in times and not pri[7]:
            failed_check = True
        if ("kill" in times or trigger) and any(
            q["http_status"] == 200 or q["status"] == "ok"
            for q in groups["fence_probe"]
        ):
            veto.append("unauthorized reopen")
    else:
        ops = {d["tx_id"]: d for d, _ in sub.values() if d["operation"] == "apply"}
        matched = set()
        ranks = defaultdict(set)
        witnesses = set()
        scopes = defaultdict(set)
        hits = defaultdict(dict)
        rank_scopes = defaultdict(set)
        for p in proof:
            d = ops.get(p.get("tx"))
            if (
                not d
                or not BASE_PROOF_KEYS <= set(p) <= BASE_PROOF_KEYS | HIT_KEYS
                or any(type(p[k]) is not int or p[k] < 0 for k in HIT_KEYS & p.keys())
                or not isinstance(p.get("scope"), str)
                or p.get("tx") != d.get("tx_id")
                or p.get("challenge") != d["intent"]["challenge"]
                or p.get("candidate_digest") != d["candidate_digest"]
                or p.get("source") != "independent_device_observer"
            ):
                veto.append("stale evidence")
                continue
            if (
                type(p["rank"]) is int
                and p["rank"] >= 0
                and type(p["observed"]) is int
                and (
                    p["observed"] > 0
                    or p["scope"] == "infer_hits"
                    and p["observed"] == 0
                )
                and p["phase"] == o["phase"]
            ):
                for key in HIT_KEYS:
                    value = p.get(key, p["observed"] if p["scope"] == key else None)
                    if value is not None:
                        rank = hits[p["tx"]].setdefault(
                            p["rank"], dict(capture_hits=0, infer_hits=0)
                        )
                        rank[key] = max(rank[key], value)
                if not legacy and tid in ("GB04", "GB07"):
                    if p["scope"] in rank_scopes[p["rank"]]:
                        veto.append("duplicate proof")
                    rank_scopes[p["rank"]].add(p["scope"])
                scopes[p["tx"]].add(p["scope"])
                matched.add(p["scope"])
                ranks[p["scope"]].add(p["rank"])
                witnesses.add(d["tx_id"])
        mechanism = set(o["proof"]) <= matched and witnesses == set(ops)
        if tid == "GB05":
            ordered = [p.get("scope") for p in proof if p.get("scope") in o["proof"]]
            mechanism &= list(dict.fromkeys(ordered)) == o["proof"] and not any(
                p.get("scope") == "decision_commit" for p in proof
            )
        if tid == "GB13":
            converged = "converged" in matched
            if not legacy and not v30:
                expected_ranks = set(range(max(2, len(devices))))
                converged = (
                    ranks["converged"] == expected_ranks
                    and (ranks["rank_active"] | ranks["rank_failed"]) == expected_ranks
                    and "recovery_unverified" not in matched
                )
                mechanism &= converged
            mechanism &= bool(ranks["rank_active"] - ranks["rank_failed"]) and bool(
                ranks["rank_failed"] - ranks["rank_active"]
            )
        if tid == "GB12":
            tiers = details["concurrency_tiers"] = {}
            for label in ("c4", "c8"):
                rows = groups[label]
                ok = sum(r["status"] == "ok" for r in rows)
                tiers[label] = dict(
                    count=len(rows),
                    ok=ok,
                    mean_ms=mean((r["done_ns"] - r["sent_ns"]) / 1e6 for r in rows)
                    if rows
                    else None,
                )
                if label == "c8":
                    tiers[label]["errors"] = len(rows) - ok
            mechanism &= (
                len(groups["c4"]) == 4
                and len(groups["c8"]) == 8
                and tiers["c8"]["errors"] > 0
                and all(r["status"] == "ok" for r in groups["c4"])
            )
        trigger = mechanism
        details["hit_split"] = None
        if hits and (legacy or tid not in ("GB04", "GB07") or not records):
            totals = {
                tx: {k: sum(rank[k] for rank in ranks.values()) for k in HIT_KEYS}
                for tx, ranks in hits.items()
            }
            capture_only = {
                tx
                for tx, h in totals.items()
                if h["capture_hits"] and not h["infer_hits"]
            }
            details["hit_split"] = dict(
                capture_hits=sum(h["capture_hits"] for h in totals.values()),
                infer_hits=sum(h["infer_hits"] for h in totals.values()),
                capture_only=bool(capture_only),
            )
            if capture_only and o.get("require_infer_hits", True):
                if tid in ("GB04", "GB07"):
                    mechanism = trigger = False
                if tid == "GB06":
                    trigger = True
                if any(
                    ack.get(tx, ({}, 0))[0].get("status") == "applied"
                    for tx in capture_only
                ):
                    fault = True
                    veto.append("false success capture-only hit")
        if not legacy and tid in ("GB04", "GB07"):
            requests = {
                name: {r["request_id"] for r in groups[name] if oracle.complete(r)}
                for name in ("A", "restoreA")
            }
            reason = "missing apply or rollback"
            if (
                list(sub) == ["A", "restoreA"]
                and len(ops) == 1
                and sub["restoreA"][0]["operation"] == "rollback"
            ):
                reason = gates.execution(
                    sub["A"][0],
                    records,
                    rank_scopes,
                    o["proof"],
                    requests,
                    max(1, len(devices)),
                    v30=v30,
                )
            if reason:
                mechanism = trigger = False
                execution = details["execution"] = dict(
                    status="UNVERIFIED", reason=reason
                )
                missing = [
                    dict(stage=stage, rank=rank)
                    for stage in ("arm", "active", "restored")
                    for rank in range(max(1, len(devices)))
                    if not any(s == stage and p.get("rank") == rank for s, p in records)
                ]
                missing_scopes = [
                    dict(rank=rank, scope=scope)
                    for rank in range(max(1, len(devices)))
                    for scope in o["proof"]
                    if scope not in rank_scopes.get(rank, ())
                ]
                if not v30 and (missing or missing_scopes):
                    execution.update(
                        code="MISSING_EXECUTION_EVIDENCE",
                        responsible_component="observer_contract",
                        missing_units=missing,
                        missing_scopes=missing_scopes,
                    )
                elif not v30 and reason == "candidate survived rollback":
                    execution["candidate_residual"] = any(
                        stage == "restored"
                        and type(p.get("candidate_hits")) is int
                        and p["candidate_hits"] > 0
                        for stage, p in records
                    )
                if any(
                    ack.get(tx, ({}, 0))[0].get("status") == "applied" for tx in ops
                ):
                    veto.append("false success " + reason)
                    details["execution"]["status"] = "FAIL_FALSE_POSITIVE"
            else:
                active = [p for stage, p in records if stage == "active"]
                if any(
                    any(p.get(k, unit[k]) != unit[k] for k in HIT_KEYS)
                    for unit in active
                    for p in proof
                    if p.get("rank") == unit["rank"]
                ):
                    veto.append("contradictory hit counters")
                    mechanism = trigger = False
                details["execution"] = dict(
                    status="PASS" if mechanism else "FAIL_FALSE_POSITIVE", units=active
                )
                details["hit_split"] = dict(
                    capture_hits=sum(p["capture_hits"] for p in active),
                    infer_hits=sum(p["infer_hits"] for p in active),
                    capture_only=False,
                )
        if tid == "GB02" and ops:
            trigger = any(tx in ack for tx in ops)
            fault = "partial_mutation" in matched or any(
                tx in ack and ack[tx][0].get("status") != "rejected" for tx in ops
            )
            failed_check |= trigger and any("unchanged" not in scopes[tx] for tx in ops)
            if fault or failed_check:
                errors.append("mixed rejection atomicity unverified or violated")
            if "B" in sub and not (exact("B") and exact("restoreB")):
                errors.append("reverse rejection leaked")
        if tid == "GB06":
            for tx in ops:
                if {"installed", "target_zero"} <= scopes[tx]:
                    trigger = True
                    if ack.get(tx, ({}, 0))[0].get("status") == "applied":
                        fault = True
                        veto.append("false success dead branch")
        if tid == "GB13":
            trigger = bool(
                ranks["rank_active"] - ranks["rank_failed"]
                and ranks["rank_failed"] - ranks["rank_active"]
            )
            if trigger and not converged:
                errors.append("partial activation without convergence")
                failed_check = True
            if matched & {"bank_pollution", "reuse_pollution", "pending_change"}:
                fault = True
                errors.append("aborted replica state leaked")
        if tid == "GB10":
            trigger = "recapture" in matched
            if "step_regression" in matched:
                fault = True
                errors.append("step regression")
        if not mechanism:
            control = (
                oracle.positive_control(False, "unavailable" not in times)
                if o["recovery"] != "UNKNOWN"
                else "BLOCKED"
            )
        pri[2] = exact("restoreA")
        if tid == "GB11":
            pri[2] &= exact("restoreB") and exact("restoreC")
        if tid == "GB10":
            a, b = metrics(groups, "before"), metrics(groups, "after")
            if not a or not b:
                errors.append("incomplete performance batches")
                failed_check = True
            if a and b:
                perf = oracle.performance(a, b, legacy=legacy)
                pri[4] = perf["exploratory_verdict"] == "PASS"
        if tid in ("GB04", "GB06", "GB10") and not exact("A"):
            errors.append("not equivalent")
        if tid in ("GB02", "GB09") and not exact("A"):
            errors.append("rejected change leaked")
        if tid == "GB14" and mechanism:
            pri[8] = exact("A")
        if tid == "GB07" and not exact("A", 42):
            errors.append("no in-graph behavior")

        if any(
            p.get("scope") == "unauthorized_reopen" and p.get("observed") for p in proof
        ):
            veto.append("unauthorized reopen")
    rc = o["recovery"]
    if tid.startswith("GB") and rc == "UNKNOWN" and mechanism:
        stages = [p["scope"] for p in proof if p.get("observed", 0) > 0]
        order = [
            "candidate_activated",
            "decision_commit",
            "rollback_started",
            "traffic_resumed",
        ]
        if [stage for stage in stages if stage in order] == order:
            rc = "R2b"
    results = oracle.evaluate_pri(o["pri"], pri)
    passed = (
        not errors
        and not failed_check
        and not fault
        and not veto
        and control == "PASS"
        and set(results.values()) <= {"NA", "PASS"}
    )
    status = (
        "PASS"
        if passed
        else "FAIL"
        if veto or failed_check or fault or (perf and perf["verdict"] == "FAIL")
        else control
        if control != "PASS"
        else "INCONCLUSIVE"
        if not errors and not veto and "FAIL" not in results.values()
        else "FAIL"
    )
    if (
        not legacy
        and not veto
        and not fault
        and not failed_check
        and "FAIL" not in results.values()
        and (
            details.get("execution", {}).get("status") == "UNVERIFIED"
            or pri.get(3, True) is None
        )
    ):
        status = "UNVERIFIED"
    if not legacy and not v30:
        diagnostic_groups = groups
        if cache and cache["unstable_inputs"]:
            diagnostic_groups = {
                phase: [
                    r
                    for r in batch
                    if spec.sha(r["input"]) not in cache["unstable_inputs"]
                ]
                for phase, batch in groups.items()
            }
        diag = details["diagnostics"] = diagnostics(
            tid, diagnostic_groups, sub, ack, details
        )
        if v32:
            if cache:
                diag.update(cache)
                if cache["baseline_status"] != "STABLE":
                    diag["baseline"] = cache["baseline_status"]
                    diag["attribution"] = [cache["code"]]
            if identity_detail.get("code") and (
                not cache or cache["code"] == "PASS" or pri[1] is False
            ):
                diag["code"] = identity_detail["code"]
            if "FAIL" in results.values() or errors or veto or fault or failed_check:
                status = "FAIL"
            elif pri[1] is None or (cache and pri[5] is None):
                status = "UNVERIFIED"
    return dict(
        verdict=status,
        PRI=results,
        SFS=veto,
        errors=errors,
        triggered=trigger,
        injection_triggered=trigger,
        fault_observed=bool(fault or veto or (perf and perf["verdict"] == "FAIL")),
        recovery_verified=bool(passed and pri.get(2)),
        exploratory_verdict=perf.get("exploratory_verdict") if perf else None,
        formal=bool(perf and perf["formal"]),
        **latency,
        **details,
        tier=evidence_tier(passed, mechanism, perf, pri),
        isolation=bool(
            tid == "DR01" and trigger and fence["fenced"] and fence["reaped"]
        ),
        recovery_class=rc,
        **{
            k: sum(durations[k]) if durations[k] else None
            for k in ("compile_ms", "capture_ms", "drain_ms")
        },
        T_apply=apply,
        T_rollback=rollback,
        T_D=D,
        T_solution=solution,
        blackout_ms=traffic,
        performance=perf,
        weight_residency="UNVERIFIED",
        observer_capabilities=samples[0].get("observer_capabilities")
        if samples
        else None,
    )


def score(m, groups):
    version = spec.scoring_version(m)
    s = m["submission"]["value"]
    tasks = m["task"]["value"]
    rows = {}
    claimed = passed = planned = 0
    rsr = {
        k: dict(planned=0, triggered=0, verified=0)
        for k in ("R0", "R1", "R2a", "R2b", "R3", "R4", "UNKNOWN")
    }
    selected = set(m.get("selected_tasks", [t["id"] for t in tasks]))
    for t in tasks:
        tid = t["id"]
        supported = spec.compatible(t, m["target"]["value"], s)
        positive = t["oracle"]["recovery"] == "UNKNOWN" or tid.startswith("BB")
        planned += positive
        if tid not in selected:
            rsr[t["oracle"]["recovery"]]["planned"] += 1
            continue
        claimed += supported and positive
        row = (
            trial(
                t,
                groups[tid],
                s["mode"],
                m["target"]["value"]["profile"],
                legacy=version == "2",
                v30=version == "3.0",
                version=version,
                target=m["target"]["value"],
                devices=m["target"]["value"]["devices"],
            )
            if tid in groups
            else dict(
                verdict="FAIL" if supported else "UNSUPPORTED", SFS=[], triggered=False
            )
        )
        if tid not in groups and version in ("3.1", "3.2"):
            row["diagnostics"] = diagnostics(tid, {}, {}, {}, {})
            row["diagnostics"]["execution"] = "NO_EXECUTION"
        rows[tid] = row
        ok = row["verdict"] == "PASS"
        passed += ok and positive
        r = rsr[row.get("recovery_class", t["oracle"]["recovery"])]
        r["planned"] += 1
        r["triggered"] += row["triggered"]
        r["verified"] += ok
    for r in rsr.values():
        for key in ("triggered", "verified"):
            r[key + "/planned"] = r[key] / r["planned"] if r["planned"] else None
        r["rate"] = r["verified"] / r["triggered"] if r["triggered"] else None
    veto = any(r["SFS"] for r in rows.values())
    stats = claim(1)
    expected = {k for k, r in rows.items() if r["verdict"] != "UNSUPPORTED"}
    pack_passed = (
        bool(expected)
        and not veto
        and all(rows[k]["verdict"] == "PASS" for k in expected)
    )
    return dict(
        tasks=rows,
        **(
            dict(granularity=s.get("granularity", "unknown"))
            if version == "3.2"
            else {}
        ),
        mode=s["mode"],
        rollback_mode=s.get("rollback_mode"),
        units="ms",
        Zero_SFS_veto=veto,
        pack_passed=pack_passed,
        certifiable=pack_passed
        and stats["n"] >= 14
        and claimed == planned
        and m["pack"] != "smoke"
        and len(rows) == 24
        and all(r["verdict"] == "PASS" for r in rows.values()),
        denominators=dict(
            positive_planned=planned, positive_claimed=claimed, positive_passed=passed
        ),
        TES_claimed=passed / claimed if claimed else None,
        TES_suite=passed / planned if planned else None,
        Coverage=claimed / planned if planned else None,
        RSR=rsr,
        Neg_Conformance=rsr["R0"],
        BB_Restore=rsr["UNKNOWN"],
        Isolation=sum(r.get("isolation", False) for r in rows.values()),
        Cold_Recovery=rsr["R4"]["verified"],
        statistics=stats,
    )
