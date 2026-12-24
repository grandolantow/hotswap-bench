# HotSwap-Bench operator handbook

Start in `hotswap-bench/`. Use Python 3.11+ on macOS or Linux. Offline commands use the standard library and start no remote jobs. For the shortest check, run **one** command from the first three rows.

| Goal | Command |
|---|---|
| Mock smoke, four tasks | `python3 -m hsb quickstart --engine mock --skip-selftest` |
| RSInfer serial, CPU simulation | `./scripts/run_rsinfer.sh --mode serial --dry-run` |
| RSInfer graph, CPU simulation | `./scripts/run_rsinfer.sh --mode graph --dry-run` |
| Mock smoke plus all 40 conformance cases | `python3 -m hsb quickstart --engine mock` |
| Mock BB01–08 including latency checks | `python3 -m hsb quickstart --engine mock --pack core --skip-selftest` |
| Simulate all six graph tasks | `python3 -m hsb quickstart --engine rsinner --mode graph --dry-run --pack compatible` |
| Verify frozen and v3 catalogs | `python3 -m hsb validate` |
| Inspect available tracks | `python3 -m hsb list-packs` |

**Read the result.** Expect `REPLAY_RC=0`, `pack_passed=True` and `Zero_SFS_veto=False`. RSInfer also prints `READY <pid>`, `OBSERVER_READY` and `HOST_STOPPED pid=<pid>`. Replay checks reproducibility. A valid replay may describe a failed trial, in which case quickstart exits nonzero. A single exploratory run has `certifiable=False`.

Find the scorecard at the printed `RUN_DIR/scorecard.json`. Keep the sibling `.hsb-roots/` with the journal. Recheck with `python3 -m hsb replay "$RUN_DIR"` after setting `RUN_DIR` to the printed path. Use `--out PATH` for a different output root. Each managed host has a private `host-*/` with `host.log`, `events.sqlite` and a target description.

## RSInfer on an already allocated Linux Ascend host

**Omitting `--dry-run` starts a real engine.** Use a prepared vLLM-Ascend environment and local weights. No reservation or SSH is performed. Check settings without launching an engine with `python3 -m hsb doctor --engine rsinner --mode graph --model /model`.

| Goal | Command |
|---|---|
| Serial eager, one visible device | `./scripts/run_rsinfer.sh --mode serial --model /model` |
| Graph TP2, two visible devices | `./scripts/run_rsinfer.sh --mode graph --model /model` |
| Explicit checkout and task | `python3 -m hsb quickstart --engine rsinner --rsinner-dir ../rsinner --model /model --mode auto --only BB06,BB07` |

The wrapper runs from the project root. Use absolute paths when calling it from elsewhere. Discovery tries `--rsinner-dir`, `RSINNER_DIR`, the adjacent `../rsinner` checkout and the installed package, in order. The model comes from `--model`, `HSB_MODEL` or `/model`. An explicit invalid checkout is an error. CPU simulation needs no checkout, model or accelerator.

* Serial smoke runs BB01–04. Serial `--pack compatible` adds BB06 and BB07 with prefix caching. Graph smoke exercises canary abort and compile rejection (GB05, GB09). Graph `--pack compatible` adds GB07, GB08, GB11 and GB13.
* `auto` defaults to serial and selects graph for GB task IDs. Use separate commands for BB and GB. The launcher sets the socket, Python search path, observer, snapshot client, allocator hook, PID and database. Keep device visibility consistent with the lab's assigned devices.
* Dry runs use a child process, socket pairs, the real adapter and simulated transactions. Graph evidence includes a synthetic SQLite journal and synthetic binary identities for GB07. Real GB07 still requires independent installed-artifact and restored-hit evidence. An observer that only supplies scope votes cannot pass. Missing HBM or allocator readings leave memory unverified.
* A failed startup prints the host log tail. Check model path, engine environment and device count first. Never reuse another host's socket or SQLite database. `doctor` inspects files and configuration only.

## Custom HTTP service and external agent

Smoke-test the starter offline with `python3 -m hsb run --target targets/mock-online.json --submission adapters/template/submission.json --pack smoke`. The first line is the run path. The runner already replays the journal before writing the card.

For a real service, copy `adapters/template/` to `adapters/my_engine/`. Map `adapter.py` to the engine's transaction API. The sample forwards JSON to `POST /control` on the completion host. Expose OpenAI-compatible streaming completions with token IDs. The observer starts empty. Add independent evidence before declaring graph capabilities. With the actual Linux service PID, model and endpoint set, run `python3 -m hsb run --target targets/linux-ascend-online.json --submission adapters/my_engine/submission.json --only BB01`.

For an external agent without an adapter, stage the exchange with `python3 -m hsb quickstart --engine agent --signals-dir ./signals --task BB01`. Read the printed protocol and start the responder before launching the judge. Use separate directories for exchange and private evidence.

```sh
HSB_ROOT_PID="$SERVICE_PID" HSB_ENDPOINT=http://127.0.0.1:8000/v1/completions HSB_MODEL=/model python3 -m hsb quickstart --engine agent --signals-dir ./signals --task BB01 --launch
```

The responder watches `signals/<run_id>/BB01/` for `task.md`, `access.json` and `<tx_id>.json`. Apply the operation exactly once and atomically publish `<tx_id>.receipt` before the deadline. Acknowledge successful apply with `{"tx_id":"…","status":"applied","version":"A"}`. For rollback use `restored` and the target. For rejection use `rejected` and the unchanged base. Follow the operation's actual target, including the later hidden challenge.

## Track 3 and metrics

* Inspect a full task as judge with `python3 -m hsb render-md --task DW01`. The 42 task descriptions are available. The current live runner executes the frozen 24-task suite subject to adapter support.
* Export only the public projection with `python3 -m hsb export-blind --task RS03 --out ./blind`. Give the participant only `blind/RS03.json`. Keep the printed SHA-256 digest outside the exchange. Use a fresh directory for each export. The digest covers the canonical projection before adding its digest field. Runtime isolation is still required.
* Check four capability cards with `python3 -m hsb score-metrics8 examples/metrics8.json`. The example is synthetic. Replace it with measured sections 01–08. Without judge context, unknown coverage and safety fields stay null. To include verdicts supply `{"metrics":{…},"context":{…}}` using the keyword arguments of `hsb.metrics8.render_four_card_summary`.
* Run developer checks with `python3 -m pytest -q tests` and `ruff check .`. Keep all pinned tasks, workloads, fixtures and both catalog files unchanged.
