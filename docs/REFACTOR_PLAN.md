# CrowdGPT-Server refactoring plan and recovery notes

## Resume here

Read the agent handoff in the sibling repository at
`CrowdGPT/docs/HANDOFF.md` for the tested revisions, current
verification results and first steps for the next change.

**Client Phase 4B complete, 2026-12-19.** Client commit `b67b42c` moved the
background worker into `crowdgpt_client/transport/lifecycle.py`. See
`CrowdGPT/docs/TRANSPORT.md` for handoff and shutdown behavior.
Next is **Phase 4 in CrowdGPT-Server**. Characterize submission sessions
and validation before separating payload parsing from durable commit.

The two Git repositories are independent. Both use the branch
`code_seperate` (spelling intentional). The table records the original phase checkpoints.

| Milestone | CrowdGPT | CrowdGPT-Server |
| --- | --- | --- |
| Starting revision | `5e30218` | `5a23e53` |
| Phase 1, codec extraction | `4d01ae2` | `0382cb1` |
| Phase 2, hardware and settings | `a5db4a3` | `f0b555b` |
| Phase 2 entry point | `client.py`, 10,076 lines | `server.py`, 10,579 lines |

Use [Code structure](CODE_STRUCTURE.md) for current ownership. The companion
repository has its own `docs/REFACTOR_PLAN.md` with the other half of this
plan. Future module paths below are proposals. Locate functions by symbol
because the line numbers will change.

### Main sync after Phase 2 (2026-12-19)

Merged client `dfea3e2` and server `987f508` into the respective
`code_seperate` branches. The pre-merge checkpoints are `b65d209` and
`d5be5f6`. No queue or lock ownership changed.

The AMD display labels use the hardware registry passed by the server.
DirectML names stay out of matchmaking. The server supplies its configured
public URL to the hardening loader and password recovery. Live SMTP and
production recovery were not exercised.

The clean Python 3.12 CPU snapshot passed the full suite below with
607 passes and one skip. A separate run of the configuration, pool
breakdown and XPU suites passed all 13 tests, including the URL
precedence test added after full-suite collection.

### Recover the working context

Run from the directory containing both repositories, originally `/workspace`.

```bash
for repo in CrowdGPT CrowdGPT-Server; do
    git -C "$repo" status --short --branch
    git -C "$repo" log -5 --oneline --decorate
    git -C "$repo" diff --stat
    git -C "$repo" diff --cached --stat
done
git -C CrowdGPT merge-base --is-ancestor 7bdc3b3 HEAD
git -C CrowdGPT-Server merge-base --is-ancestor cf4256e HEAD
```

An ancestry check exits with zero on success. If a revision is absent or
history has diverged, inspect local branches, remotes and available backups.
Compare the actual files with the milestones before resuming. Preserve
uncommitted work and inspect newer commits before following this snapshot.
The Markdown records intent and evidence. Restoring source requires the
Git objects or a source backup as well.

### Plan across both repositories

| Phase | Scope | Status at handoff |
| --- | --- | --- |
| 0 | Establish baseline tests and wire comparisons | Initial checks done. Expand fixtures with each extraction. |
| 1 | Separate Q4, NGD1 and dense conversions. Preserve legacy delivery. | Committed |
| 2 | Separate device discovery, task interpretation and server settings | Committed |
| 3 | Give server state explicit owners and preserve synchronization | Complete through 3E |
| 4 | Separate task downloads, uploads, validation and commit | Client 4B complete, server validation open |
| 5 | Isolate client model, dataset, device placement and optimizers | Planned |
| 6 | Extract pool matching, lifecycle, queue draining and aggregation | Planned |
| 7 | Reduce the training round and HTTP endpoints to orchestration | Planned |
| 8 | Finish front ends, startup, packaging and compatibility checks | Planned |

Keep the wire format, endpoint behavior, update signature scheme, persistence
schema, training math and deployment topology stable throughout the moves.
Record intentional changes to these contracts separately. Existing
`crowdgpt_ng/`, `client_legacy.py` and the server's durable `orchestrator/`
are outside the replacement scope.

### Reproduce a clean test snapshot

Use a Python environment containing the project dependencies and pytest.
The last local CPU runs used Python 3.12 at `/venv/main/bin/python`.
Check the interpreter before reuse. Client subprocess tests override `PYTHONPATH`, so dependencies
must be visible to a fresh interpreter. The client requires `-s` because it
rewraps standard output. The commands below use one pytest process.

```bash
set -euo pipefail
snapshot=$(mktemp -d)
for repo in CrowdGPT CrowdGPT-Server; do
    mkdir "$snapshot/$repo"
    git -C "$repo" archive HEAD | tar -x -C "$snapshot/$repo"
done
clean_env=(env -i PATH="$PATH" HOME="$snapshot" OMP_NUM_THREADS=2 CUDA_VISIBLE_DEVICES="" HF_HUB_OFFLINE=1)
printf 'Snapshot directory %s\n' "$snapshot"
(cd "$snapshot/CrowdGPT" && "${clean_env[@]}" python tools/build_client.py --check && "${clean_env[@]}" python -m pytest -o addopts=-s -q tests)
(cd "$snapshot/CrowdGPT-Server" && "${clean_env[@]}" python -m pytest -q tests)
```

This tests **committed HEAD only**. For an uncommitted change, copy the
changed and newly added source and test files into a fresh snapshot and
mirror intentional deletions before running the tests. Never copy live
databases, secrets, checkpoints or uploads. Keep the repositories adjacent
for integration tests. Importing `server.py` can open a database and create
keys. Use clean environment variables pointing only to disposable storage.
Offline Hugging Face mode alone does not disable all networking.

### Handoff after each change

- Keep the change small enough to revert independently. Record the baseline,
  test commands, skipped coverage and any failure that still needs attention.
- Update `CODE_STRUCTURE.md` for actual ownership and this file for remaining
  work. Record generated files and manual checks. Run `git diff --check`.
- If a change regresses behavior, reproduce it against the preceding revision
  in a separate snapshot. Revert only the affected change when authorized.
  Preserve regression fixtures and unrelated user edits.
- A source rollback cannot repair live data. Never replay production deltas,
  replace a database or roll back weights as part of a code-only refactor.

Copy this block into the next handoff and fill it with verified facts.

```text
Date and phase
Repository / branch / last tested revision
Local changes still outside Git
Modules moved and remaining callers
State owner, locks and file lifetime affected
Commands and results, including skips and untested environments
First action on resume
Rollback revision and compatibility concerns
```

## Server checkpoint

Phase 1 moved Q4 into `coordinator/codecs/engram.py` and dense weight conversion
into `coordinator/codecs/weights.py`. Phase 2 added `coordinator/config.py` and
`coordinator/hardware.py`. The entry point decreased from 10,929 to 10,829
to 10,579 lines. The configuration loaders create fresh values. The live
dictionaries and locks still belong to `server.py`.

The Phase 2 full CPU run recorded 601 passes, one skip and one failure.
The failed test searched the old file for a literal RAM limit. It now checks
`load_hardening(512)["KRUM_RAM_BYTES"]`. The focused rerun passed all 24
tests across the affected file and configuration suite. The main sync above established a clean
full-suite baseline for Phase 3. The optional
`sidecar/Crowd-v1/packing/pack_flat.py` helper was absent. Ten environment
configurations covering 62 keys matched the old settings in a one-off
comparison. The temporary comparison script is outside Git.

## Phase 3A — delta file lifetime

The pre-change server revision was `16c6eed`. Regression tests and the
rollback setup fix are in `1af512c`. A failed rollback checkpoint previously
left the round's delta paths pinned. The watchdog now releases them in
the same finally block as an apply failure. The error still reaches the
existing log and round recovery handler.

`DeltaPins` owns the counts. Tests that extract server functions inject a
fresh instance per namespace. The cleanup tick, orphan sweep and startup
cleanup take snapshots under `pool_lock`. No second mapping, new lock,
queue change, persistence change or weight update was introduced.
The isolated Python 3.12 CPU run passed 51 focused tests and 613 full-suite
tests with one skip. Live training and production recovery were not run.

```bash
python -m pytest -q tests/test_delta_pins.py tests/test_agg_queue_persistence.py tests/test_online_cleanup_and_wte_momentum.py tests/test_restart_drill.py tests/test_state_safety.py
```

## Phase 3B — online aggregation queue

The server baseline was `8dd9d45`. The persistence suite passed all 15
cases before extraction, including the new FIFO and file protection checks.
`OnlineAggregationQueue` now owns waiting entries and returns bounded lists
in arrival order. The drainer still holds `_apply_lock` and takes a batch
under `pool_lock`. Round status reads the waiting count alongside pool
statistics. Restoring and appending entries use the same queue. No schema,
wire format, lock order or weight arithmetic changed.
The isolated Python 3.12 CPU run passed 617 tests with one skip. The
focused run passed 80 tests. Three additional standalone queue tests
added after full-suite collection passed separately. No live training or
production recovery was performed.

```bash
python -m pytest -q tests/test_online_aggregation_queue.py tests/test_agg_queue_persistence.py tests/test_delta_pins.py tests/test_online_cleanup_and_wte_momentum.py tests/test_pool_lag.py tests/test_pool_times.py tests/test_event_loop_blocking.py tests/test_restart_drill.py
```

## Phase 3C — task and pool state

Starting at server `ee1b8ca` and client `8f5c73c`, the server entry point
went from 10,639 to 10,546 lines. `TaskState` owns task metadata, both
ticket indexes and the round dictionary. `PoolState` owns the pools, ready
list, assignments and waiters. Existing handlers keep aliases to these
collections. Tests that compile handlers with AST must inject owners
backed by the same collections. The watchdog, queue, matching policy,
SQLite adapter and HTTP handlers stay in the server.

Two SQLite tests reproduced invalid ticket restoration before extraction.
Recovery now populates the in-memory ticket indexes only for outstanding
assignments and retains ticket expiry. Cleanup removes expired tasks and
their paired tickets, preserves newer assignments and schedules completion
outside the locks when deltas exist. A full in-memory reset clears waiters,
tasks and both ticket caches and keeps the configured duration. This slice
does not change SQLite schema, historical round numbering or the wire format.

The full CPU suite passed 624 tests with seven warnings. The optional
`pack_flat` helper was unavailable, so one test skipped.
The final focused CPU snapshot passed 188 tests, including the restart
drill, upload path and three standalone boundary tests. The full suite
started before those three tests and the change to update the round
dictionary without briefly clearing its keys. No live GPU training or
production restart was performed.

```bash
python -m pytest -q tests/test_{task_state,round_restore,pool_and_reset_state,pool_rescue,state_safety,throughput_step_budget,online_cleanup_and_wte_momentum,agg_queue_persistence,pool_stability_and_matchmaking,restart_drill,upload_to_aggregation}.py
```

## Phase 3D — resident weights and snapshots

Starting from server `97c5f7c` and client `0dd60bc`, the server entry point
went from 10,546 to 10,479 lines. `coordinator/state/weights.py` owns
resident model and Engram references, step, the snapshot ring and readers.
Python code that used the old server globals now accesses
`server.weight_state.model`, `.engram` and `.step`. The wire fields,
checkpoint layout and aggregation math stay the same.

A new test reproduced deletion between the response header and the first
weight chunk. Selection now pins disk files before the generator is returned.
The orphan sweep includes retired snapshots with active readers. A normal
close, cancellation or an abandoned generator releases the pin. Reload,
reset and rollback invalidate stale steps. Memory readers keep the original
tensor by reference. The live fallback used when a disk snapshot cannot be
built still streams in chunks under the weights lock.

The isolated Python 3.12 CPU suite passed 633 tests with seven warnings.
One test skipped because the optional `pack_flat` helper was unavailable.
The final focused run passed 227 tests, including a concurrent cache
hit and miss during an update added after full-suite collection.

The sparse budget benchmark now uses the current projection schema and
compares unit updates in round mode with zero momentum. It explicitly
selects the reject policy for its dense-refusal case. All three sections
passed, with zero maximum weight difference for the two encodings.
The test used a 200,000-parameter CPU model. No live GPU training,
production download or multi-gigabyte deployment was exercised.

```bash
python -m pytest -q tests/test_{training_fixes,ram_budget_and_leaks,pool_stability_and_matchmaking,reload_checkpoint,throughput_step_budget,agg_queue_persistence,pool_and_reset_state,pool_rescue,state_safety,round_restore,online_cleanup_and_wte_momentum,upload_to_aggregation}.py
python tools/sparse_budget.py
```

## Phase 3E — upload state and runtime assembly

`coordinator/runtime.py` assembles all six state owners once per process.
`coordinator/state/uploads.py` owns sessions, poll results, locking and
independent processing and background permits. The entry point decreased
from 10,479 to 10,391 lines. HTTP handlers and payload processing remain
in `server.py` for Phase 4.

Three regressions reproduced before extraction. Cleanup could remove
active files based on age, missing chunks left async retries stuck and
concurrent object finalizers could both start verification. Tests now
cover these cases, interrupted chunks, worker startup failure, overlapping
retries, result expiry and owner-scoped SQLite replay after restart.
Startup drops unfinished local files. It does not resume partial uploads.

The isolated CPU suite passed 644 tests and 10 subtests. One test skipped
because the optional sidecar helper `pack_flat` was unavailable.

```bash
python -m pytest -q tests/test_{upload_state,upload_to_aggregation,event_loop_blocking,restart_drill,orchestrator_modules}.py
```

### Ordering that must survive every slice

- For nested acquisitions preserve `pool_lock → weight_state.publication_lock →
  shard_lock → weights_lock`. A cache miss releases `shard_lock` before
  waiting for publication. A cache hit only needs `shard_lock`.
  The online drainer holds `_apply_lock` and briefly enters `pool_lock`.
  Release `pool_lock` before starting the drainer. Preserve the scope covering
  both norm measurements. Keep long weight operations outside `shard_lock`.
- Online completion currently pins paths, records the queued item, appends it,
  then removes the pool. The drainer removes at most `ONLINE_AGG_MAX_BATCH`
  entries under `pool_lock`, records the batch start, waits for serving,
  applies the batch and finishes persistence before releasing pins.
- The round watchdog moves `ready_pools` and pins their paths under
  `pool_lock`. It acquires `_apply_lock` afterwards and releases references
  in a finally block. Keep this separate from online queue draining.
- `_restore_agg_queue` restores queued entries only when their files exist
  and the weight step is compatible. Interrupted `applying` rows are retired
  without replay because emergency weights may include partial work. Test
  missing files and future steps. Preserve the in-memory fallback when
  `ORCH` is unavailable.

## Later server phases

### Phase 4 — submission and validation

Extract session management from `_init_upload`, `submit_chunk`,
`_start_async_finalize` and `_finalize_upload`. Separate byte parsing and
validation from the commit portion of `process_decompressed_payload`.
Keep direct and chunked submissions on the same validation path. Check
task expiry and pool membership again at commit. Preserve executor choice,
slot deadlines, HTTP errors, status polling and the order of durable writes.
Test repeated finalization, malformed payloads, missing chunks, stale tickets,
disk failures and cleanup racing a finalizer.

### Phase 6 — matching and aggregation

Move matching and rescue policy before moving the pool lifecycle. Retain
`pool_policy.py` as the source of overflow decisions. Move queue draining
after state ownership is stable. Extract one numerical operation at a time
from `apply_round_aggregation`. Keep `krum_stream.py`, `outer_step.py` and
`anchor_step.py` in use. Compare accepted participants, step counts, norms,
momenta, final tensors and peak resident memory on the same fixed inputs.
Check a rejected update leaves the step and model unchanged.

### Phases 7–8 — API and startup

Move read-only routes first, followed by authentication, task assignment,
submission and administration. Preserve methods, paths, status codes,
response fields, authentication and middleware order. Move startup last.
Verify recovery before accepting work, a single set of background workers,
clean shutdown, `python server.py` and `server:app` in isolated environments.
Keep the complete `coordinator/` tree in deployment artifacts.

### Test groups beyond Phase 3A

```bash
python -m pytest -q tests/test_round_restore.py tests/test_pool_and_reset_state.py tests/test_pool_rescue.py tests/test_pool_stability_and_matchmaking.py
python -m pytest -q tests/test_reload_checkpoint.py tests/test_ram_budget_and_leaks.py tests/test_online_diloco_momentum.py
python -m pytest -q tests/test_upload_to_aggregation.py tests/test_engram_q4_and_guardrails.py tests/test_event_loop_blocking.py
python -m pytest -q tests/test_aggregation_v2.py tests/test_sparse_delta.py tests/test_fast_batched_sparse_agg.py tests/test_health.py
```

For storage and deployment details see [orchestrator modules](ORCHESTRATOR_MODULES.md),
[sparse deltas](SPARSE_DELTAS.md) and [deployment](DEPLOYMENT.md).
