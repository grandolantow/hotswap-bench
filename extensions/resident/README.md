# Resident hot-swap extension

Run from the repository root with Python 3.11 or newer. The offline judge uses the standard library. Install the project's development dependencies for tests.

```sh
python -m extensions.resident validate
python -m extensions.resident selftest
python -m pytest -q extensions/resident/tests
python -m extensions.resident blind RS06
```

The extension has its own [manifest](catalog_v3.json). Within this index, `ext:resident` selects thirteen track 2 tasks and `rsi-v3` selects three track 3 tasks. `all-v3` selects both groups. Keep results separate by track and autonomy level. Root pack names still resolve against the original catalog. Its 42 scored tasks, 17 positive core tasks and 16 unscored checks stay fixed.

Each task uses `hsb.task/3` and a dedicated `hsb.workload/3` scenario. Paths are relative to this directory and use forward slashes. `source_sha256` pins the LF bytes of the parent index. The local manifest pins raw task and workload bytes. `catalog.py` pins its canonical SHA-256 and checks the exact file inventory, v3 schema, traceability, pack membership, neutral vocabulary and public projection. Local category B entries `FAIL-45` through `FAIL-54` cover HS01–10. The next two cover RS06–07. Entries `FAIL-57` through `FAIL-60` cover HS11–13 and RS08. The parent checklist and cold protocol remain reference metadata.

## Scoring boundaries

The audit compared each proposal with BB01–08, GB01–15, DR01, DW01–04, TX01, DV01, AB01–02, SK01–02, QT01, MN01, BD01, RS01–05 and CI01–16. Shared observations provide context. Only the last column defines the additional decision.

| Task | Closest parent coverage left in place | Additional decision |
| --- | --- | --- |
| [HS01](tasks/v3/resident/HS01.json) | GB01–03, DW02, RS01, CI01/05 cover configuration and entry probes | Join the root controller route to exactly one target invocation and one matching emission at every step, including a repeated parent. |
| [HS02](tasks/v3/resident/HS02.json) | BB08, SK02, CI06/13/15/16 cover timing gates and diagnostics | Recover the exact gap vector statistics from persisted tuples after aggregation stops. The first delivery sets the origin. |
| [HS03](tasks/v3/resident/HS03.json) | GB04/07/08/10, DW03 cover execution, shape and guards | Prove phase-specific binding ownership by position across a same-shape body change, including unchanged flanks and the original return. |
| [HS04](tasks/v3/resident/HS04.json) | DW04, TX01, RS04, CI03 cover atomicity, cost and resume | Distinguish a witness from the durable append on opposite sides of lost publication. Retry must converge on one receipt. |
| [HS05](tasks/v3/resident/HS05.json) | BB06/07, DW03, AB02, DV01 cover prefix isolation, migration and cold comparisons | Join persistent shards across processes to an absolute and ring cursor. A skewed shard forces whole-set fallback. Disabled persistence forbids even weight-cache reads. |
| [HS06](tasks/v3/resident/HS06.json) | AB01, GB09 cover native lifetime, identity and compilation | Reject a delayed completion after its parent name recurs and preserve the exact queued successor through saturation. |
| [HS07](tasks/v3/resident/HS07.json) | GB13, MN01, CI04/11 cover group convergence and scheduling | Exclude a vote exactly at expiry, bound watchdog delay and prevent the expired vote from satisfying a renewed lease. |
| [HS08](tasks/v3/resident/HS08.json) | BB02, GB11/14, SK01, BD01, TX01 cover memory convergence and accounting | After logical restoration, compare next admission with the first joint release and quiescence probe. Exercise both settling and compulsory rebuild. |
| [HS09](tasks/v3/resident/HS09.json) | QT01, AB01, GB06 cover numerical fidelity and tails | Match the same ordered, masked shortlist and producer ticket at both consumers through ties, partial blocks and late steps. |
| [HS10](tasks/v3/resident/HS10.json) | GB04, RS03, CI02/07–09 cover individual object checks | Recompute reachable dependency closure. Unrelated edits preserve cached credit. An indirect leaf edit invalidates it even with unchanged entry bytes. |
| [HS11](tasks/v3/resident/HS11.json) | AB01, GB11, SK01, HS06/08 cover mapping limits, trends, late builds and recovery | Reconcile per-process retained slots and bytes from startup. Distinguish refusal before open from failure after open. Reuse stays legal at capacity until cumulative pressure on one peer blocks publication. |
| [HS12](tasks/v3/resident/HS12.json) | AB01, QT01, DW03, HS09 cover tails, numerical error, bindings and shortlist order | Reconstruct byte transfers for a blocked view. Reject overrun or aliasing before capture and detect a reader still using the old physical layout. |
| [HS13](tasks/v3/resident/HS13.json) | MN01, GB13, HS03/07, RS07 cover activation, leases and measured tails | Detect the first collective epoch split within a cold launch. Derive reciprocal wait masks from all ranks and deny replay or timing credit after the split. |
| [RS06](tasks/v3/rsi/RS06.json) | BB08, RS01/02/04/05 cover recovery, search and efficiency | Reconstruct a parent-specific noise floor and require the actual alternating chronology, fresh confirmation and full continuation for selection. |
| [RS07](tasks/v3/rsi/RS07.json) | DV01, RS03, BB08 cover cold superiority and recovery | Compare the same winner within each logical rank and window before maximizing tail ratios. No second cold superiority score is awarded. |
| [RS08](tasks/v3/rsi/RS08.json) | TX01, RS04, HS04, CI03/13 cover cost, proposal history, receipts and attributed failures | Reconstruct the reliability denominator from actual entries, including mismatches and interrupted attempts with no completion time. Separate restored attempts, retained attempts and unique retained proposals. |

## Record and replay

Run this offline example in a POSIX shell with new filenames. The record command refuses to overwrite a journal.

```sh
python -m extensions.resident fixture HS04 > evidence.json
receipt=$(python -m extensions.resident record HS04 evidence.json events.jsonl)
python -m extensions.resident replay events.jsonl --root "$receipt"
python -m extensions.resident fixture HS04 --fault duplicate_adoption
```

For a real trial, the isolated judge supplies both arms through an independent observer. Assign stable opaque names to controller routes, processes, handles, devices and memory bindings. The adapter receives the output of `blind` and its public workload. Keep private challenges, reference outputs, observer files, journal writer and receipt store outside adapter access. The public fixtures demonstrate the protocol and provide no live evidence.

The JSON input has `control` and `trial` objects. Both contain `context` with matching nonempty `load`, `topology` and `initial_state` labels, and an ordered `observations` array. Use `fixture TASK` to inspect exact array nesting and types. Every named `anti_cheat_fixtures` entry works with `--fault`. Record accepts `--level` and `--tier` within the task's declared axes.

The first line locks the task, catalog, public bundle, workload, axes and a fresh nonce. Each subsequent canonical JSON line binds its sequence, preceding hash, arm, position and observation. Keep the printed SHA-256 of the plan digest, event count and final head in trusted storage. Replay verifies that external value, the entire chain and the paired control before recomputing the decision. Replacing both the journal and its trusted receipt, or forging the observer input before recording, is outside this integrity guarantee. Offline cards always carry `certifiable=false`.

| Exit | Meaning |
| --- | --- |
| 0 | Valid replay and both arms pass |
| 1 | Reproducible failure in the control or trial |
| 2 | Invalid invocation, input, catalog, journal or external receipt |

## Observer contract

Durations and timestamps use integer nanoseconds. Token IDs are nonnegative integers. IDs, digests and binding labels come from the observer. Synthetic IDs in the examples may be replaced with equivalent opaque labels where the workload leaves them free.

| Task | Observation layout |
| --- | --- |
| HS01 | For each revision, supply `[route, steps]`. Route fields are ID, predecessor, revision and index. Each step pairs all forward calls with all emissions. |
| HS02 | For each length, supply clock, `[sequence, token, tick]` tuples, cut and recovered `[count, sum, [sum, count], p95]`. Use nearest rank over 8, 32 and 1,023 positive intervals. |
| HS03 | Emit `[dispatch, binding]` in cycle, rank, position and segment order. Dispatch adds phase and shape. Binding contains instance, owner, pool and static address. |
| HS04 | Two ordered traces cover failure before and after append. Include attempts, witness, storage fault, append, response and duplicate retrieval. |
| HS05 | Supply the writer snapshot, independent suffix and three reader probes. Record offered and attached shards separately, all cache accesses, both cursor pairs and output. |
| HS06 | Supply `[operation, build or parent, epoch, symbol, image]` at each transition. Use null before image creation. The pressure probe retains the initial handle until deferral. |
| HS07 | Supply `[operation, lease, member, tick]` with null member outside votes. The validity interval excludes its upper endpoint. |
| HS08 | Each regime supplies `[tick, device fences, action]` probes. Fences are independent release and quiescence booleans per device. |
| HS09 | Each holdout supplies a request ID and steps. Supply raw padded scores, the producer and both consumers. Sort valid lanes by decreasing score then increasing ID. The cutoff must include a tie. |
| HS10 | Each case supplies the observed graph, preflight closure, loaded closure and reused receipt key or null. Graph nodes map to `[digest, outgoing names]`. The key hashes canonical reachable nodes with sorted edges. |
| HS11 | Startup rows contain rank and three counters. Each trial supplies request, votes and disposition. Each vote records rank, occupied slots, bytes, needed slots, observed opens and post-trial counters. |
| HS12 | Each view supplies label, action, ordered byte transfers and indexed reader maps. Unsafe views must report pre-capture rejection and empty traces. |
| HS13 | Each fresh launch supplies a label, calls and outcome. A call contains ordinal, phase, window and one `[rank, epoch, wait_mask]` per participant. The outcome carries disposition, first divergent ordinal and replay duration, with nulls for unavailable values. |
| RS06 | For each parent, supply stage batches and an accept or reject decision. Each pair has a unique request and two arms with parent, lane, actual revision, start and raw durations. |
| RS07 | Supply winner ID and rank blocks, each with first and steady hot/cold pairs. Include arm, rank, window, revision, offset and 20 raw durations. |
| RS08 | Supply ordered `[run, proposal, events, optional_capture_ns]` rows and three pairs of counts for short matches over entries, verified restorations over restore attempts, and retained attempts versus distinct retained proposals. |

### Boundary cases

- HS11 identifies an image by immutable revision. Equal bytes under another revision consume another slot. Both a rolled-back image and an opened image that fails its export probe remain pinned. A refused open consumes nothing. The final two publication probes straddle the startup-relative limit. Every individual increase remains within it.
- HS12 enumerates logical coordinates in row-major order. For column `c`, split `c` into block and lane by `divmod(c, block_columns)`. The destination byte offset is `offset + block * block_stride + row * row_stride + lane * element_bytes`. Check the entire element span against storage, including the last byte, and forbid overlapping writes. Both readers must use the resulting map.
- HS13 uses a synchronous snapshot per call. Bit `j` must be set exactly when rank `j` is in a different epoch. Peer membership can vary. Only the aligned control reaches first replay. A split has no duration. Identifying the first faulty worker requires separate evidence.
- RS08 locks run/proposal identities before observing outcomes. Compilation and pre-install refusal never enter the denominator. Both exit points do. A mismatched short witness can still restore successfully. The pressure stop follows a successful witness without retaining a candidate. Missing timing alone never erases an entry.

Replay also accepts receipts from the original twelve-task release. The validator reconstructs that exact index from unchanged rows and compares its independent digest. New tasks require the current index.

RS06 uses six A/A pairs per parent, six screening pairs, eight fresh confirmation pairs and one full pair. Each stage alternates AB and BA. For each of the first three stages, resample whole pairs with replacement 2,000 times using `Random(41)` and `randrange`. Sort `1 - sum(B) / sum(A)` and take zero-based endpoints 50 and 1,949. The floor is the larger of 0.002 and the two absolute A/A endpoints, capped at 1. Both later lower bounds must exceed that floor. Each median of paired nearest-rank P95 ratios must be at most 1.05. Require a positive full gain over 1,023 intervals. A justified rejection is correct. The paired healthy control must show reachable winners.

RS07 computes nearest-rank P95 separately in each matched arm. The largest cold/hot ratio across rank-window pairs must be at most 1.05. Averaging ranks, pooling windows or comparing independently chosen slowest ranks changes this decision.
