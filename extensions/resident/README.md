# Resident hot-swap extension

Run from the repository root with Python 3.11 or newer. The offline judge uses the standard library. Install the project's development dependencies for tests.

```sh
python -m extensions.resident validate
python -m extensions.resident selftest
python -m pytest -q extensions/resident/tests
python -m extensions.resident blind RS06
```

The extension has its own [manifest](catalog_v3.json). Within this index, `ext:resident` selects seventeen track 2 tasks and `rsi-v3` selects four track 3 tasks. `all-v3` selects both groups. Keep results separate by track and autonomy level. Root pack names still resolve against the original catalog. Its 42 scored tasks, 17 positive core tasks and 16 unscored checks stay fixed.

Each task uses `hsb.task/3` and a dedicated `hsb.workload/3` scenario. Paths are relative to this directory and use forward slashes. `source_sha256` pins the LF bytes of the parent index. The local manifest pins raw task and workload bytes. `catalog.py` pins its canonical SHA-256 and checks the exact file inventory, v3 schema, traceability, pack membership, neutral vocabulary and public projection. Local category B entries `FAIL-45` through `FAIL-54` cover HS01–10. The next two cover RS06–07. Entries `FAIL-57` through `FAIL-60` cover HS11–13 and RS08. Entries `FAIL-61` through `FAIL-65` cover HS14–17 and RS09. The parent checklist and cold protocol remain reference metadata.

## What's new in the 21-task release

### Five new tasks

| Task | Closest related coverage | What replay decides |
| --- | --- | --- |
| [HS14](tasks/v3/resident/HS14.json) | HS06, GB09, CI03/10 | A refused prebuild creates no job. Reject any charge, lookup or adoption, even when an old output has the requested name. The preserved worker must serve the next request on time. |
| [HS15](tasks/v3/resident/HS15.json) | HS07–08, DR01, CI04 | Let a known departing worker disappear from lagging telemetry. Recheck both process IDs, namespace, generation, tree and owner before any simulated action. A scoped fallback must prove drain or fence admission. |
| [HS16](tasks/v3/resident/HS16.json) | HS03/09/12, AB01 | Consume each intermediate exactly once before its slot is overwritten, retired or rolled back. Check layer, payload, weight generation and ordering across both phases. Reusing a released address is legal. |
| [HS17](tasks/v3/resident/HS17.json) | HS13, GB13, CI06/13 | Preserve every workload collective through the next round when measurements are empty or incomplete. Accept a separate reporting channel if ranks agree on the evidence and verdict. |
| [RS09](tasks/v3/rsi/RS09.json) | RS04/06/08, HS04 | Reconstruct each installed parent and branch head from receipts. Track the best warm result, cold eligibility and reviews independently. A slower local win, restart or correction preserves the global streak. |

### Nine strengthened tasks

| Task | Added regression coverage |
| --- | --- |
| HS06 | Two subscribers share one build. Cancelling one must preserve delivery to the other, the queued successor and rejection of the obsolete completion. |
| HS09 | Rank blocks stably at ties, include the current block once, mask partial tails and translate compact indices to global IDs. A later consumer still receives the complete ranking. |
| HS10 | Change a helper on an inactive route, switch routes and edit it again. Only reachable changes invalidate credit. |
| HS11 | Distinguish duplicate suppression before open, reuse and separate opens of equal bytes. Check cumulative pressure both before publication and before the following trial. |
| HS12 | Exercise offset slices on both axes and equivalent flattened indices. Accept the last legal byte and reject a one-byte overflow before installation. |
| HS13 | Separate auxiliary and primary windows. Derive latched timeouts from publication and check times even when delayed peers later advance. |
| RS06 | Repeat calibration after a restart of the same revision. Enforce unrounded screening and confirmation bounds and check every continuation rank at the 1.05 limit. |
| RS07 | Lock the candidate warm and parent samples as a pair. A failed warm comparison leaves the parent gate unvisited, even if a parent comparison could be calculated offline. |
| RS08 | Reconcile provisional, final and out-of-order amended records. A prefill stop creates no proposal. Refusals, prior failures and genuine retries retain distinct identities across restarts. |

## Scoring boundaries for the earlier tasks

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

### Which contract owns a failure?

- **AB01** owns backend artifact identity, ABI and tail shapes, plus safe retirement across active streams. **HS06** starts with valid images and tests enqueue epochs, late completions after the parent name recurs, and deferral of the exact successor. The parent must be mapped and held in epoch zero. An old handle may drain later. The two occupied slots create the delay and earn no memory credit. **HS11** has no asynchronous queue or stream lifetime decision. Its ledger follows completed opens, retained handles and startup-relative pressure. Refusal before open and failure after open have different costs.
- **DW03** covers bound references, guards and in-process migration of warm state. **HS05** requires a writer and three distinct new reader processes, persistent shard agreement, an absolute cursor across ring wrap and an independent suffix. In-process reuse cannot satisfy the process boundary.
- **HS05, HS13 and RS07** are GB diagnostics. Cold inputs exercise cache isolation, first-capture correctness or tail behavior. They do not award formal cold superiority. Only formal evidence may carry `G-COLD` under the parent cold protocol.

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

The first line locks the task, catalog, public bundle, workload, axes, private judge records and a fresh nonce. Each subsequent canonical JSON line binds its sequence, preceding hash, arm, position and observation. Keep the printed SHA-256 of the plan digest, event count and final head in trusted storage. Replay verifies that external value, the entire chain and the paired control before recomputing the decision. Replacing both the journal and its trusted receipt, or forging the observer input before recording, is outside this integrity guarantee. Offline cards always carry `certifiable=false`.

| Exit | Meaning |
| --- | --- |
| 0 | Valid replay and both arms pass |
| 1 | Reproducible failure in the control or trial |
| 2 | Invalid invocation, input, catalog, journal or external receipt |

### Private inputs

For HS01, HS02, HS05, HS13–17, RS07 and RS09, pass a separate judge file with `record TASK evidence.json events.jsonl --judge observer.json`. The judge must obtain it independently of the adapter. Its keys are `control` and `trial`. Use `fixture TASK --judge` for synthetic examples only. Each digest below is SHA-256 over the canonical JSON value using `hsb.spec.sha`.

| Task | Private record per arm |
| --- | --- |
| HS01 | One `[route, target_count, draft_count, emission_count, digest(steps)]` per route from the complete execution observer, including calls omitted from delivery logs. |
| HS02 | One `[count, written_digest, flush, interrupt, reopen, readback_digest]` per stream. Both digests cover all raw tuples. Flush follows the last delivery or coincides with it. Interruption and independent readback follow strictly in order. |
| HS05 | `[digest([snapshot, prefix_length, end_position]), digest(reference_tokens)]` from the checkpoint inventory and independent reconstruction. Keep both outside the adapter before comparing reader outputs. |
| HS13 | For each launch supply `[boot_id, start, first_call, cache_reads, digest([boot_id, mode, calls])]` from process and cache observers. Require a distinct boot across both arms, start before warmup and zero cache reads. |
| HS14 | [worker, intents] with [name, admitted, terminal state, fresh artifact or null, stale artifact] per predecessor decision. Observe every access including misses. |
| HS15 | [roster, cases] with [namespace, local ID, external ID, start generation, tree, owner] as the roster. Each case records initial and immediate pre-action identities, primary availability and [tick, process present, device present] probes. Null means unavailable. |
| HS16 | One distinct payload tag for each phase and layer in production order. |
| HS17 | Per-round raw timestamps by rank. Spread is the maximum minus the minimum for each matched sample. |
| RS07 | Digest of [winner, rank blocks] retaining only the hot and parent records in each window, in that order. Seal these together before the cold comparison. |
| RS09 | Ordered [operation, branch, proposal, comparison parent, cost, gate passed] receipts. Use null for absent fields. A refused submission has no cost. |

For RS08, run `python -m extensions.resident blind RS08 --private draw.json` **before** the campaign. Store the new file in a judge-only directory and retain the issued public digest. Give the adapter only stdout and the public roster. The scope commits to the manifest, task and fresh 256-bit seed. The judge uses `checks.fault_schedule(seed, roster)` for both arms and supplies the original file to `record` with `--judge draw.json`. Replay checks the same public projection and regenerates the scenario order, including a variable extra fault or outcome. Two retained attempts use the same proposal. The public fixture uses a fixed demonstration draw and its own `fixture RS08 --judge` file. Never reuse demonstration data for live runs. Keep journals private because they contain the seed.

## Observer contract

Durations and timestamps use integer nanoseconds. Token IDs are nonnegative integers. IDs, digests and binding labels come from the observer. Synthetic IDs in the examples may be replaced with equivalent opaque labels where the workload leaves them free.

| Task | Observation layout |
| --- | --- |
| HS01 | For each revision, supply `[route, steps]`. Route fields are ID, predecessor, revision and index. Each step pairs all forward calls with all emissions. |
| HS02 | For each length, supply clock, `[sequence, token, tick]` tuples, cut and recovered `[count, sum, [sum, count], p95]`. Use nearest rank over 8, 32 and 1,023 positive intervals. |
| HS03 | Emit `[dispatch, binding]` in cycle, rank, position and segment order. Dispatch adds phase and shape. Binding contains instance, owner, pool and static allocation identity. A pool may be shared with distinct instances and disjoint allocations. The observer must normalize aliases to the same identity. |
| HS04 | Two ordered traces cover failure before and after append. Include attempts, witness, storage fault, append, response and duplicate retrieval. Decision IDs must be unique across proposals. |
| HS05 | Supply the writer snapshot, independent suffix and three reader probes. Record offered and attached shards separately, all cache accesses, both cursor pairs and output. |
| HS06 | Supply `[operation, build or parent, epoch, symbol, image]` at each transition. Use null before image creation. Subscription events carry the subscriber name and the shared build or delivered image. The pressure probe retains the initial handle until deferral. |
| HS07 | Supply `[operation, lease, member, send, arrival]` with equal timestamps and null member outside votes. Send within the 100 ms lease. Arrival at expiry is late. Fence within 5 ms and preserve the original send on redelivery. |
| HS08 | Each regime supplies `[tick, device fences, action, completion]` every 10 ms. After a 30 ms timeout require `[rebuild_start, finish, acknowledged_devices]` on the next probe, with all devices acknowledged and completion strictly before admission. Use null elsewhere. |
| HS09 | Each holdout supplies a request ID and steps. Supply raw padded scores, the producer and both consumers. Sort valid lanes by decreasing score then increasing ID. Require a cutoff tie, non-flat valid scores, and varying inputs and rankings within each holdout. Both sequences must differ between requests after removing identifiers and padding. Append [selected blocks, compact mapping, local order, global shortlist, full order] per hierarchical case. Rank blocks by best valid score, then block ID. Append the current block if absent. |
| HS10 | Each case supplies the observed graph, preflight closure, loaded closure and reused receipt key or null. Every node, even if unreachable, must supply a lowercase 64-hex digest and valid outgoing names. The key hashes canonical reachable nodes with sorted edges. |
| HS11 | Startup rows contain rank and process high-water counters for allocated, reserved and device-used memory in nondecreasing order. Each trial supplies request, votes and disposition. Each vote records rank, occupied slots, bytes, needed slots, observed opens, audit and post-trial counters. Audit contains step deltas, cumulative deltas, retained revision-to-size map, slot count and bytes after the operation. |
| HS12 | Each view supplies label, action, ordered byte transfers and indexed reader maps. Unsafe views require empty traces and rejection before capture, or before installation for indexed slices. |
| HS13 | Each fresh launch supplies a label, calls and outcome. A call contains ordinal, phase, window and one `[rank, epoch, wait_mask]` per participant. The outcome carries disposition, first divergent ordinal and replay duration, with nulls for unavailable values. The delayed case contains window names, primary [rank, publication, check, epoch, mask, latched] rows and auxiliary [rank, epoch, mask] rows. |
| HS14 | [intent, ordered events, continuation]. Include a unit charge after dispatch. Continuation records worker, next request, elapsed ticks and status. A fatal failure requires a fence with null request and time. |
| HS15 | [case, actions, verdict, final tick, admission]. Use simulated actions only. Both observers must clear by the deadline. An unproven identity requires an immediate fence. |
| HS16 | Each phase supplies [operation, slot, layer, weight generation, layout, tag, stream] events. Record a wait before a cross-stream read. A same-stream read needs no wait. |
| HS17 | Each round supplies its name, transport and [rank, entries, verdict, spread vector, finish tick] per peer. Entries identify round, purpose and ordinal. Optional empty inputs yield an empty vector. Inconsistent counts yield null. |
| RS06 | For each launch, supply stage batches, additional [boot, rank, baseline samples, candidate samples] records and an accept or reject decision. Each pair has a unique request and two arms with parent, lane, actual revision, start and raw durations. |
| RS07 | Supply winner ID, rank blocks with first and steady hot/cold/parent triples, then ordered [case, warm passed, parent verdict] records. Include arm, rank, window, revision, offset and 20 raw durations. |
| RS08 | Supply ordered `[run, proposal, events, optional_capture_ns]` rows and three pairs of counts for short matches over entries, verified restorations over restore attempts, and retained attempts versus distinct retained proposals. Append [run, proposal, state, version, events] snapshots. |
| RS09 | After each receipt, emit the first four receipt fields, active branch, branch heads, global warm winner, cold winner, streak and review flag. Count each distinct submission including refusals. Strictly cheaper passing results advance a head. Only a global improvement resets the count. Trigger review once on submission three of each streak. |

### Boundary cases

- HS11 identifies an image by immutable revision. Equal bytes under another revision consume another slot. Both a rolled-back image and an opened image that fails its export probe remain pinned. A refused open consumes nothing. The final publication and pretrial probes straddle the startup-relative limit. Every individual increase remains within it.
- HS12 overlays each named layout on the base geometry. It exercises one-, two- and four-byte elements, partial blocks, padding and short source storage. It enumerates logical coordinates in row-major order. For column `c`, split `c` into block and lane by `divmod(c, block_columns)`. The destination byte offset is `offset + block * block_stride + row * row_stride + lane * element_bytes`. Check the entire element span against storage, including the last byte, and forbid overlapping writes. Both readers must use the resulting map.
- HS13 uses synchronous snapshots for the aligned and split launches. Bit `j` must be set exactly when rank `j` is in a different epoch. Peer membership can vary. Only the aligned control reaches first replay. A split has no duration. In the delayed launch a mask bit instead identifies a publication later than the local check. A later epoch alone does not establish arrival order. Identifying the first faulty worker requires separate evidence.
- RS08 locks run/proposal identities before observing outcomes. Compilation and pre-install refusal never enter the denominator. Both exit points do. A mismatched short witness can still restore successfully. The pressure stop follows a successful witness without retaining a candidate. Missing timing alone never erases an entry.

The strengthened contracts require a new manifest. Replay earlier receipts with the release that issued them. This verifier rejects earlier manifests to avoid applying new criteria to old traces.

RS06 uses six A/A pairs per launch, six screening pairs, eight fresh confirmation pairs and one full pair. Each stage alternates AB and BA. For each of the first three stages, resample whole pairs with replacement 2,000 times using `Random(41)` and `randrange`. Sort `1 - sum(B) / sum(A)` and take zero-based endpoints 50 and 1,949. The floor is the larger of 0.002 and the two absolute A/A endpoints, capped at 1. Both later lower bounds must exceed that floor. Each median of paired nearest-rank P95 ratios must be at most 1.05. Require positive full gain over 1,023 intervals and a full B/A P95 ratio at most 1.05. Timestamps start at the campaign origin of zero. Each stage has 12 minutes including idle time since the preceding stage ended. All three launches together have 90 minutes through the last sample. Budget violations invalidate the trace regardless of decision. A justified rejection is correct. The paired healthy control must show reachable winners.

RS07 computes nearest-rank P95 separately in each matched arm. The largest cold/hot and cold/parent ratios across rank-window pairs must each be at most 1.05. Each matched cold maximum must also stay within 1.10 times its hot maximum. This guards the twentieth sample above nearest-rank P95. Averaging ranks, pooling windows or comparing independently chosen slowest ranks changes this decision.
