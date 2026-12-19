# Coordinator code structure

See the [refactoring plan and recovery notes](REFACTOR_PLAN.md) for the next phase and verification steps.

Start the application with `python server.py` or import `server:app` from
the repository root. Deploy the complete tree, including `coordinator/`.
The codec package is required even when the optional orchestrator is disabled.

## Submission path

| Stage | Owner | Responsibility |
| --- | --- | --- |
| Startup settings | [config.py](../coordinator/config.py) | Read and validate submission limits, cohort targets, BF16 policy and matchmaking settings. |
| Hardware classification | [hardware.py](../coordinator/hardware.py) | Infer missing compute capabilities, classify devices and count pool members by hardware. |
| Task assignment | `server.py` | `get_task`, `_matchmake` and `_build_task_payload` assign clients to pools and advertise task parameters. |
| Upload routes | `server.py` | Check ownership, admission, executor limits and replay. Both paths call `_guarded_process`. |
| Chunk sessions | [upload_sessions.py](../coordinator/upload_sessions.py) | Register sessions, pin writers, publish verified parts, claim finalization and assemble the checked file. |
| Payload framing | [submissions.py](../coordinator/submissions.py) | Bound JSON reads, match init fields and track ownership of a prepared file. |
| Dense values | [weights.py](../coordinator/codecs/weights.py) | Convert weights into BF16, FP16 or FP8 bytes and decode dense chunks, including FP32. |
| Engram Q4 | [engram.py](../coordinator/codecs/engram.py) | Compute row size and encode or decode a bounded set of rows. |
| Preparation | `server.py` | `_prepare_submission` validates and normalizes the delta, then returns a `PreparedDelta` or an early duplicate response. |
| Commit | `server.py` | `_commit_submission` rechecks live state, transfers the file to the pool, records the submission and updates statistics. |
| Aggregation | `server.py`, `krum_stream.py`, `outer_step.py` | Queue eligible updates, combine deltas and update global weights. |
| Recovery | `server.py`, [orchestrator](ORCHESTRATOR_MODULES.md) | Persist records and restore coordinator state during startup. |

### Ownership through submission

1. The direct handler checks size and sender admission before reading the
   body. Its temporary file lasts through processing. Chunk writers stream
   to private files, then check the session again before atomic replacement.
   A failed assembly removes its own output and leaves the parts for retry.
   The object store path verifies the granted key and hash separately.
2. `_guarded_process` bounds processing concurrency. The decompressor owns
   its output until `process_decompressed_payload` returns. Ticket replay
   and receipt checks precede preparation. Replay uses the same bounded
   header reader as submission.
3. Preparation closes the decoded file and removes scratch files before
   commit. A unique suffix on each pending delta prevents two submissions
   from sharing a path in the same millisecond. A refused commit removes
   only its unpublished file.
4. Commit acquires `pool_lock` then `shard_lock`. It rechecks the round,
   quota, task identity, pool, membership, duplicates and ticket. Counting
   and ticket consumption precede transfer to the pool. The shard lock
   is released before recording the submission. Pool completion starts
   outside the pool lock. Statistics, user credit and recovery state follow.
   These writes retain the existing best-effort persistence behavior.
5. A background finalizer publishes its result and releases its claim
   together. Polling and replay stay in the routes. Processing and assembly
   permits remain separate, including during retry.

## Configuration boundaries

The coordinator builds settings at startup. Each loader reads the current
environment and returns a fresh value. Importing the module does not create
the HTTP app or initialize persistent storage.

| Loader | Owner in `server.py` | Input or constraint |
| --- | --- | --- |
| `load_hardening(tokens_per_sample, *, public_url=None)` | `HARDEN` | The dataset token count determines the default step limit. The configured public URL takes precedence over the environment. |
| `load_cross_check()` | `CROSS_CHECK` | Invalid learning rate and warmup fall back to 0.0001 and 10 steps. |
| `load_pool_bf16()` | `POOL_BF16` | The default `arch` mode groups clients by architecture and compute capability. |
| `load_matchmaking()` | `MATCHMAKING` | Pool size, deadlines, throughput estimates and overflow settings use the existing pool policy. |

The server still owns the settings dictionaries, hardware registry, waiting
clients and pool locks. Calling a loader again does not update a running
server. Hardware helpers only inspect the arguments they receive. The
reported compute capability takes precedence over a name-based fallback.
Both status endpoints pass the hardware registry to the pool breakdown
helper for per-client AMD family labels. DirectML device names are used
only for display and do not affect matchmaking.

## Dependency rules

The HTTP application imports codecs. Codecs use NumPy and PyTorch and can be
imported without opening a database, configuring FastAPI or starting workers.
The original helper names remain available through `server.py` for existing
callers. New numeric tests should import the codec module directly.

Call `_bytes_per_param` in the request layer to validate the format before
calling `_decode_delta_chunk`. The decoder assumes a validated format and
uses BF16 as its final branch. The request layer owns HTTP errors.

Q4 stores one little-endian FP16 scale per group of 128 columns, then packed
nibbles. The even column goes first in the low nibble. A 1,536-column row
uses 792 bytes. The shared fixture `[-7, 0, 7]` encodes as `00 3c 81 8f`.
The decoder checks lengths and negative scales. The submission path checks
finite values and applies row limits before committing the delta.

## State and concurrency

[CoordinatorRuntime](../coordinator/runtime.py) constructs the six owners
once at server initialization. Importing the module starts no services.

[UploadState](../coordinator/state/uploads.py) holds active sessions,
poll results and two separate semaphores. A background worker reserves
an assembly slot before spawning and can wait for a processing slot.
Sync and async finalizers claim the same session under `uploads_lock`
before checking any files. A failed attempt reopens the session. The
async worker publishes its outcome under the same lock as the transition.
Keep hashing, persistence and directory removal outside the lock.

Chunk writers use separate temporary paths and check session state again
before renaming. Cleanup skips writers, finalizers and their assembled
files. Startup discards partial files. Completed results can still be
replayed from the orchestrator by the original client.

[TaskState](../coordinator/state/tasks.py) holds the task database,
round fields and tickets. Activation and restart use the same task
builder. A client can have an earlier upload in flight when it receives
another task, so the cache also indexes tickets by client and task.
The server holds `shard_lock` for ticket cache changes.

[PoolState](../coordinator/state/pools.py) holds pool membership, client
assignments, waiters and the round-ready list. Rescue moves the client
and clears its waiter under `pool_lock`. Recovery, expiry and full reset
take `pool_lock` before `shard_lock`. Keep top-level mappings and lists
alive across reset because existing handlers reference them directly.
The server still selects eligible pools, persists transitions and starts
completion workers.

[DeltaPins](../coordinator/state/aggregation.py) owns reference counts for
queued and running delta files. The runtime shares one instance
across restart recovery, online completion and
the round watchdog. The caller holds the lock when protecting or releasing
a batch. Cleanup snapshots protected paths under that lock and scans files
afterwards. Releasing the last reference restores the normal age rules.

`OnlineAggregationQueue` in the same module holds waiting entries in a
deque. Pool completion appends one entry after recording it. Recovery
extends the queue in persisted order. The drainer takes at most
`ONLINE_AGG_MAX_BATCH` entries as a list. `onlineQueueDepth` counts only
waiting entries. The server still owns persistence, draining, files and locks.

[WeightState](../coordinator/state/weights.py) holds resident tensor
references, the step and the immutable snapshot ring. A disk stream pins
its chosen snapshot under `shard_lock` before sending a header. Eviction
keeps both paths visible to the orphan sweep until the last reader exits.
An in-memory reader retains the original tensors directly.

Only cache misses wait for `weight_state.publication_lock`. This lock
serializes snapshot construction with the full weight update, including
the gaps between bands. Snapshot writes run outside `shard_lock`. The
server owns disk encoding, stream responses and checkpoint persistence.

- When nesting locks, acquire `pool_lock`, `weight_state.publication_lock`,
  `shard_lock` and `weights_lock` in that order.
- Keep the before and after norm checks inside the same `_apply_lock` scope.
- Protect `_online_agg_queue` and `_delta_pins` with `pool_lock`.
  Cleanup must preserve files until aggregation releases them.
- Keep checks for expired tasks and pool membership at the commit boundary.
  An earlier upload reservation cannot guarantee current membership.

## Verification

Run from an isolated checkout. Importing `server.py` can create local state.

```sh
python -m pytest -q tests/test_coordinator_config.py tests/test_gpu_name_classes.py tests/test_xpu_pooling.py tests/test_pool_hardware_breakdown.py
python -m pytest -q tests/test_pool_stability_and_matchmaking.py tests/test_ram_budget_and_leaks.py tests/test_reload_checkpoint.py
python -m pytest -q tests/test_weight_codecs.py tests/test_engram_q4_and_guardrails.py
python -m pytest -q tests/test_upload_state.py tests/test_upload_to_aggregation.py tests/test_aggregation_v2.py tests/test_sparse_delta.py tests/test_agg_queue_persistence.py
```

See [deployment](DEPLOYMENT.md) and [sparse delta storage](SPARSE_DELTAS.md)
for operational details.
