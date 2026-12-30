# HotSwap-Bench 3.2

## 30-second Quickstart

From `hotswap-bench/` with Python 3.11+, choose one command. These checks run locally on CPU without vLLM, a model, a device or environment variables.

```sh
python3 -m hsb quickstart --engine mock --pack smoke --skip-selftest
./scripts/run_rsinfer.sh --mode serial --dry-run
./scripts/run_rsinfer.sh --mode graph --dry-run
```

Look for `REPLAY_RC=0` and `pack_passed=True`. The scorecard is under the printed `RUN_DIR`. Omit `--skip-selftest` for all 52 conformance cases. **Removing `--dry-run` starts a real RSInfer engine on the local host.**

See [AGENTS.md](AGENTS.md) for one-command live serial and graph runs, custom HTTP adapters, the external agent protocol, blind exports and metrics. Run `python3 -m hsb doctor` for preflight or `python3 -m hsb list-packs` to explore the 42 scored tasks and 16 separate Adapter-CI checks.

## Documentation & Results Archive

| Document | Summary |
|---|---|
| [00_SHARE_INDEX.md](./docs/00_SHARE_INDEX.md) | Sharing index, one-glance navigation, 60-second command sheet, and copy-ready evaluation prompts |
| [01_design_architecture.md](./docs/01_design_architecture.md) | Design principles, v1–v3 evolution, four-track architecture, anti-cheat checks, and `metrics8` contract |
| [02_benchmark_catalog.md](./docs/02_benchmark_catalog.md) | Full catalog of 42 scored tasks, 16 Adapter-CI checks, 12 packs, and 90/90 traceability mapping |
| [03_evaluation_results.md](./docs/03_evaluation_results.md) | Ascend 950DT hardware evaluation matrix, historical archive replays, v3.0/v3.1/v3.2 verification, and GO/NO-GO capability boundaries |

## Frozen v2.2 protocol

v2.2 separates capture and inference hits, checks memory growth across restores, and compares BB08 outputs and performance at concurrency 1 and 8. Set `HSB_COLD_RESTART_CMD` to restart a clean Base service after BB08 (optional stdout lines `READY <pid>` and `ENDPOINT <url>`). Without a cold control, parity stays unverified. v2.1 journals remain replayable.

Run from this directory using Python 3.11 or newer. The Judge, mock and hook clients use the standard library. Only the resident rsinner host needs the engine environment. Tests use pytest.

```sh
python3 -m hsb validate
python3 -m hsb render-md --task BB01
python3 -m hsb selftest --all-cheats
python3 -m hsb run --target targets/mock-online.json --submission mock/submission.json --pack smoke --out runs
python3 -m hsb run --target targets/mock-serial.json --submission mock/submission.json --pack smoke --out runs
python3 -m hsb replay runs/<id>
python3 -m pytest -q tests
```

The first output line of run gives the path. The second is the scorecard. A completed run can contain failed trials. `hsb run` and `hsb replay` use deterministic exit codes: `0` pass, `1` failed trial, `2` protocol or usage error, `3` evidence tamper or integrity failure. `hsb replay` verifies integrity and reproduces decisions without reading the saved scorecard (returning `0` on intact replay); pass `replay --require-pass` to also return `1` when the benchmark verdict failed. Empty journals fail closed as `NO_EXECUTION`. Preserve the separate .hsb-roots directory or use replay --root-digest with the independently retained digest. HSB_ANCHORS selects a private root directory. Runs use a new ID, exclusive creation, a chained journal, mirrored indexes and sealed read-only files. Keep the Judge, root store, independent observer and trace pipe in a separate permission domain. A shared UID or administrator can rewrite both evidence and anchor. These runs are labelled trusted_lab.

## Protocol

Tasks, targets, submissions and fault fixtures have independent locks. catalog.json pins distributed problem and workload bytes. Only the penultimate prompt token is reserved for a hidden nonce. The last token selects 71 or control 72. The completion contract requires integer token_ids, greedy generation, fixed length and no retries. Chat transport can decode text separately. Text alone cannot satisfy a token-ID task. A tiny nonunit repetition penalty requests prompt metadata from the eager sampler. Prefix and context results describe observable behavior only.

A CLI submission invokes its command with apply or rollback and a path to one operation. Return exactly one JSON object with tx_id, status and version. Successful statuses are applied or restored. Rejection preserves the current version. Hooks must deduplicate identical operations and reject conflicting reuse. An ambiguous delivery fences further submissions. Investigate pending state before resuming. The Judge measures elapsed milliseconds externally. The commit check in BB01 observes persistence, while the actual commit remains inside the hook.

For agent or human mode set command to an empty list and HSB_SIGNALS to an exchange directory. The Judge publishes task.md, access.json and individual <tx>.json operations below <run>/<task>. Publish <tx>.receipt atomically with the CLI receipt format. ready is accepted as applied. Timing starts at release. Keep the private run directory separate from the exchange.

Smoke includes BB01–04. Core includes BB01–08. Every run locks all 24 tasks. `--only BB01,BB05` overrides pack selection. Coverage and TES_suite use all 17 positive tasks. Smoke can pass the requested pack at 4/17 coverage. Each run has one independent trial and cannot certify reliability. TES counts positive tasks, including paired positive controls. Recovery-only cases are in RSR. Each task chain is one trial. R0 covers paired rejection. UNKNOWN reports observable restoration. Recovery classes require independent boundary evidence. A false success or mixed response vetoes certification. Three within-service rounds are exploratory. BB08 includes warmup, matched sham, active alarm and recovery. Throughput includes prefill. The pure performance evaluator accepts independent paired blocks with matched sham ratios, requires at least 14 and uses a conservative one-sided Student bound and exact sign test. A single run never certifies formal performance. The archive fixture covers an uncommitted revert.

## Judge profile 3 on the frozen tasks

New run manifests lock `schema_version=3` and `scoring_version="3.2"`. Unversioned v2.1/v2.2, v3.0, and v3.1 manifests remain replayable with their original rules. Replay success (`REPLAY_RC=0`) means the decision was reproduced; use `replay --require-pass` to gate on benchmark pass (`0` pass / `1` failed trial / `2` protocol or usage error / `3` evidence tamper or integrity failure). Read the task verdict and SFS veto separately.

* **PRI-1 role-aware process identity (`scoring_version="3.2"`)** anchors sealed serving roots and model workers by generation tuple at `identity_seal`, enforces device-plane ownership (`SHADOW_DEVICE_PROCESS` SFS veto on thin-proxy external device churn), separates listening vs. client sockets, drains ephemeral helpers per transaction, and supports operator-approved `target.identity_policy` + participant-declared `submission.control` (unapproved clean helpers report `UNVERIFIED_HELPER` with `certifiable=False` rather than a false engine-restart `FAIL`).
* **BB06 prefix-cache attribution (`scoring_version="3.2"`)** runs pre-apply repeated baseline and judge-controlled cache-flush hit/miss checks (optional `HSB_CACHE_OBSERVER` plus response `cached_tokens`), separating `BASELINE_UNSTABLE`, `CACHE_INCONSISTENT`, `UPDATE_INCORRECT`, `ROLLBACK_INCORRECT`, and `CACHE_NOT_EXERCISED` (preventing disabled prefix cache from claiming pass).
* **GB04 and GB07** require the ordinary proof scopes on each rank plus three independent `scope=execution` records per rank. The runner stamps the observer stage. At `arm`, pin the current binary digest and expected new binary digest independently of the intent. At `active` and `restored`, report the installed digest, matching graph digest, a completed request ID from the corresponding batch and window-local capture, inference, graph replay and Python decode counters. Restored inference counts the old binary and requires zero candidate hits. See [the synthetic record builder](mock/execution.py) for the wire fields. The lab must establish these facts from dispatch evidence. Scope-only adapters cannot certify these tasks.
* **BB02 and GB11** sample each device before apply, after the benchmark, after rollback and after quiescence. The trusted executable in `HSB_MEMORY_OBSERVER` receives the cycle letter and checkpoint as arguments. It must synchronize the relevant streams and print one JSON object with `allocated_mb` and `reserved_mb` maps keyed by the same device IDs as the independent process table. Missing readings leave PRI-3 unverified. Mock runs use synthetic telemetry.
* **BB08** evaluates BOTH active-candidate (`active`) and restored-Base (`after`) performance independently against `before` (gating `PRI-4` on active and recovery Pareto checks while preserving Base `cross_round_drift`), supports optional `HSB_COLD_RESTART_CMD` (cold Base) and `HSB_COLD_CANDIDATE_CMD` (cold candidate speedup), and stratifies scorecards by optional `submission.granularity`. Independent observer records of the form `{"phase_times":{"drain_ms":1,"compile_ms":3,"capture_ms":2}}` must fit the transaction acknowledgment wall time within 1%. Missing phase timings remain unknown. The DV01 helper `oracle.candidate_cold_delivery` checks winner identity and parity only. Cold Base improvement and formal independent blocks need separate evidence.
* **Self-test** runs the original 20 end-to-end scenarios plus 32 paired v3 conformance cases (`V3-X01..V3-X32`, 52 total). The paired cases use in-memory evidence, including process-role identity, cache attribution, active performance, recovery attribution, utilization, blind inputs and combined changes. These checks validate supplied records and do not establish hardware provenance or sandbox isolation.

## Isolation and mechanism evidence

On Linux run the Judge where the service process tree, listening socket, cgroup and device table are visible. Use a dedicated cgroup and restricted network managed by the lab. Set HSB_TRACE_PIPE to a dedicated readable tracefs pipe with sched_process_exec, sched_process_exit and sched_process_fork enabled when available. Sampling alone cannot prove uninterrupted weight residency. PID file descriptors stay registered until each trial ends. Device memory and OS identity do not establish weight continuity. Mock automatically uses Unix socket pairs if local bind is denied. Its worker owns policy in a separate process. Same-PID exec is simulated. Mock DR01 kills and reaps only that owned child. Real DR01 runs last and requires a disposable Linux service, pidfd support, `--allow-destructive` or `HSB_ALLOW_DESTRUCTIVE=1`, and `HSB_RESTART_CMD`. Set `HSB_KILL_PID` to a worker descendant to avoid automatic deepest-child selection. The Judge sends SIGKILL, checks reaping and zombies, and requires a 503, connection refusal or reset before restart. The trusted restart command must launch the replacement with its own redirected logs, wait for readiness and exit with a final PID line or a `READY <pid>` line. The Judge reattaches and verifies exact cold outputs. No device memory reclamation guarantee follows from PID exit.

For Extended set HSB_OBSERVER to an independent executable. The Judge passes one JSON object on stdin containing stage (arm, active, restored), operation and fixture. The provider arms the fault and emits newline-delimited facts from trusted observations. It must verify installed candidate identity against the operation, audit actual dispatch and validate the named conditions in oracle.proof. Each record has tx, candidate_digest, phase, scope, challenge, rank, observed and source. Copy the operation tx_id, candidate_digest and intent.challenge. The digest binds the public intent. The provider must independently bind the actual installed code. Use source independent_device_observer, the task phase and a positive integer count of witnessed facts. For example target_zero counts verified zero-hit controls. A submission cannot supply this stream. Without independent evidence, mechanism certification stays blocked. Hardware-specific injectors, protected process isolation, tracing and formal independent machine restarts must be supplied by the lab.

## Linux Ascend Host

Use an isolated, reserved eager 4B replica and a matching engine checkout. The default submissions declare smoke. Use `adapters/redrsi/submission_core.json` for BB01–08, GB01/02/06/10 and DR01. Set `HSB_OBSERVER=$PWD/adapters/redrsi/observer.py` for mechanism tests. Use `--only` to name individual GB tasks or `--pack compatible` for the declared suite. Run each profile separately. The commands assume this directory and /model. Supply the actual service PID and existing generation token through the environment. Use HSB_ENDPOINT and HSB_MODEL for different addresses or served names.

```sh
export PYTHONPATH="$PWD:$PWD/../rsinner:${PYTHONPATH:-}"
export HSB_ROOT_PID="${HSB_ROOT_PID:?set resident HTTP PID}"
export OPEN_RSI_CONTROL_TOKEN="${OPEN_RSI_CONTROL_TOKEN:?set generation token}"
export HSB_SAMPLER="$(python3 -c 'import importlib.util as u; print(u.find_spec("vllm.v1.sample.sampler").origin)')"
export HSB_STATE="$(mktemp -d)"
python3 -m hsb run --target targets/linux-ascend-online.json --submission adapters/redrsi/submission.json --pack smoke
```

Use a clean baseline with the exact deployed Sampler.forward source. The adapter stores original and prior sources, checks selected and unselected canaries before commit and deploys the inverse for restoration. If your runtime uses a different sampler, configure HSB_MODULE and HSB_SAMPLER for the matching class and verify metadata support. HSB_NAIVE=1 activates --naive-bare-revert only for an isolated negative demonstration. It can leave a committed change active. Discard that replica afterward.

For isolated raw trials set `HSB_NO_CANARY=1` to skip sampler canaries, `HSB_RAW_SCHED=1` for a scheduler without commit support or `HSB_RECAPTURE=1` for decode graph recapture. GB02 submits both field orders and journals live limits before cleanup. GB06 keeps the unhit helper staged through observation and then reverts it. GB10 uses empty recapture and pre-commit revert. For GB10 set `HSB_STEP_TRACE_JSON` to a fresh C1 report with clean_A/restored_A c8_96 traces and apply_diag, or a JSON object with before/after maps of 896 and 900 stream milliseconds and a recapture boolean. The file must change after arm or identify this tx_id. Missing evidence cannot certify the mechanism.

The timing arrays are milliseconds in transaction order. T_op_ack includes adapter work. T_first_effect uses the first selected verification completion, T_verified the final completion in that batch. Both exclude foreground sampling waits. T_judge_overhead reports those waits. T_persist_verify measures the additional BB01 batch. T_D holds D apply only. T_rollback includes final restoration. A three-round BB08 reports an exploratory verdict. Formal evidence requires independent paired blocks.

Start the serial host from a fresh shell with the engine environment. Wait for READY and use its PID in the second terminal.

```sh
PYTHONPATH="$PWD:$PWD/../rsinner:${PYTHONPATH:-}" python3 -m adapters.rsinner.serial_host --model /model
HSB_ROOT_PID="${HSB_ROOT_PID:?set READY PID}" python3 -m hsb run --target targets/linux-ascend-serial.json --submission adapters/rsinner/submission.json --pack compatible
```

The serial host warms one request before READY. It uses a single eager worker, max length 8192 by default and one request at a time. Use `--max-model-len 512` for short smoke runs or `--enable-prefix-caching` with the default length and `adapters/rsinner/submission_extended.json` for BB06 and BB07. The worker sampler selects requests from prompt metadata. `--legacy-select` retains the original host-side selection RPC for comparison. The serial host makes no online claim.

For a separate GraphReplica lab target set `HSB_OBSERVER=$PWD/adapters/rsinner/observer.py` and `HSB_RSINNER_DB` to its SQLite journal. The provider reads events since arm, including per-rank canary observations. Set `HSB_RSINNER_SNAPSHOT` to a trusted executable printing the live JSON rank array from rsi_graph snapshot for independent Python counter checks. The lab target must perform graph changes, rank fault injection and same-candidate retry. The observer only reads evidence. The Judge supplies prior observer state on stdin and journals the optional snapshot written to HSB_SNAPSHOT separately from JSONL proofs.
