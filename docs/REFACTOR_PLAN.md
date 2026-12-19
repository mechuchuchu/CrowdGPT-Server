# CrowdGPT-Server refactoring plan and recovery notes

## Resume here

**Checkpoint after Phase 2, 2026-12-18.** The next implementation task is
**Phase 3A in CrowdGPT-Server**. Add regression tests for delta file lifetime
before moving any locks or changing who owns the queue. No Phase 3 production
code has been written at this checkpoint.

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
`d5be5f6`. Phase 3A is still next. No queue or lock ownership changed.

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
git -C CrowdGPT merge-base --is-ancestor a5db4a3 HEAD
git -C CrowdGPT-Server merge-base --is-ancestor f0b555b HEAD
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
| 3 | Give server state explicit owners and preserve synchronization | **Next** |
| 4 | Separate task downloads, uploads, validation and commit | Planned |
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
The last local CPU runs used Python 3.12. The temporary environment at
`/tmp/cgcheck/testenv/bin/python` may have disappeared. Check the interpreter
before reuse. Client subprocess tests override `PYTHONPATH`, so dependencies
must be visible to a fresh interpreter. The client requires `-s` because it
rewraps standard output. The commands below use one pytest process.

```bash
set -euo pipefail
snapshot=$(mktemp -d)
for repo in CrowdGPT CrowdGPT-Server; do
    mkdir "$snapshot/$repo"
    git -C "$repo" archive HEAD | tar -x -C "$snapshot/$repo"
done
export OMP_NUM_THREADS=2 CUDA_VISIBLE_DEVICES="" HF_HUB_OFFLINE=1
printf 'Snapshot directory %s\n' "$snapshot"
(cd "$snapshot/CrowdGPT" && python tools/build_client.py --check && python -m pytest -o addopts=-s -q tests)
(cd "$snapshot/CrowdGPT-Server" && python -m pytest -q tests)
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

## Phase 3A — first change to implement

Start with the smallest piece of aggregation state, the reference counts for
delta files. This affects both online and round-based training.

```bash
git grep -nE '_inflight_agg_deltas|_online_agg_queue|_protect_agg_deltas|_release_agg_deltas' -- server.py tests
python -m pytest -q tests/test_agg_queue_persistence.py tests/test_online_cleanup_and_wte_momentum.py tests/test_restart_drill.py
```

1. Inventory every reader, writer, reset and test that replaces a dictionary.
   Include `_clear_pending_deltas`, cleanup, stats, the round watchdog and
   restart recovery. Several tests extract functions from the AST of
   `server.py`. Move those tests to direct imports or inject the new helper
   explicitly. Keep the lock and file lifetime assertions.
2. Add tests before the move. Pin the same path twice, release it once and
   confirm it survives cleanup. Release again and confirm it becomes eligible
   under the normal age rules. Test an empty batch and two independent
   instances. Use temporary files and events to coordinate threads.
3. Introduce `coordinator/state/aggregation.py` with a small owner for the
   counts. Start with the existing mapping and existing `pool_lock`. Preserve
   the caller-held lock convention and the original helper signatures through
   adapters. The lock is currently defined after the helper functions.
   Construct the owner only after its dependencies exist.
4. Verify every cleanup reader observes the same mapping. A cached reference
   becomes stale if a test or reset path rebinds the global. Migrate those
   callers together. Do not maintain a second synchronized copy.
5. Test a forced exception inside aggregation. Check that protected paths are
   released by the same cleanup path and the original error remains visible.
   Keep persistence, queue order and weight arithmetic unchanged in this step.

**Exit condition:** the owner can be exercised without importing FastAPI or
opening SQLite. A second holder prevents early unlink. Both aggregation
paths release their references. All previous queue and cleanup tests pass.

## Phase 3B–3E — remaining state ownership

| Slice | Proposed owner | Dependencies and acceptance checks |
| --- | --- | --- |
| 3B | `state/aggregation.py` | Add queue operations, queue depth and bounded FIFO batches. Keep persistence calls in their current order. Test empty, partial, full and multiple batches. |
| 3C | `state/tasks.py`, `state/pools.py` | Trace `db`, `round_state`, `pools`, `ready_pools`, `client_pool_map` and waiters. Test membership, expiry, rescue, round reset and restored tickets. |
| 3D | `state/weights.py` | Track global weights, Engram weights, step and snapshot references. A held snapshot must remain readable across publication and eviction. Avoid tensor copies. |
| 3E | `state/uploads.py`, `runtime.py` | Group session state with its existing synchronization and assemble the owners once. Verify concurrent finalize, cancellation, cleanup and restart. |

### Ordering that must survive every slice

- For nested acquisitions preserve `pool_lock → shard_lock → weights_lock`.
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
