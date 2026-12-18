# MuLoCo with flexible hardware matching

**Status** — Design proposal for the first Linux CLI pilot.

## Scope and baseline

Use Muon for the model's hidden matrices and AdamW for embeddings and vectors.
Workers send endpoint-minus-parent deltas as dense NVFP4. Sparsity and error
feedback are disabled in the pilot. The coordinator decodes accepted deltas
into FP32 and applies a Nesterov outer update.

Keep the current CrowdGPT Duo available. Duo already matches compatible
backends, aligns BF16 GPU generations or card classes, and can move a
cross-generation pair onto a common FP32 profile. It also offers a vacated
seat to a compatible worker using the existing task. The flexible mode uses
these matching and replacement rules as its starting point and allows one
physical worker to serve multiple independent two-worker tasks. The first
deployment is a private coordinator with Linux CUDA CLI workers.

## Task and assignment

A **task** is one local optimizer trajectory. Its configuration is immutable
once issued. A task has one producer and one independent verifier. An
**attempt** is one worker's execution of a task in one of those roles. A
replacement verifier gets a new attempt for the same task.

| Record | Required fields |
|---|---|
| Run | Model and parameter layout, tokenizer, dataset manifest, optimizer defaults, codec version, round policy |
| Task | Run and task IDs, parent commit and checkpoint digest, data range and order, seed, effective batch and accumulation, optimizer settings and LR schedule, precision profile, optimizer step count, expected valid-token count |
| Attempt | Attempt ID, task ID, role, worker identity, hardware and software profile, lease expiration |
| Submission | Attempt and task IDs, parent digest, packet digest, completed step and token counts, upload receipt |
| Commit | Parent and new commit IDs, weights, outer optimizer state, accepted task IDs and token count, data cursor, aggregation policy |

Both workers load the same parent and initialize local optimizer state from
the same task settings. Local optimizer state starts fresh for each new task
in the pilot. A worker resuming its own attempt must restore its optimizer
state, sampler position, and completed steps. New tasks receive disjoint
token ranges. Verification reuses the task's range, with its tokens and
bytes accounted for separately from training.

### One producer with several verifiers

For an H100 and three RTX 3060s, the H100 could run independent tasks A, B,
and C sequentially from the parent pinned to each task. Each RTX 3060
replays all local optimizer steps of one task. The server compares A with A,
B with B, and C with C. Each verified pair contributes the producer's delta
and its valid-token count once. A producer's second task starts its own
trajectory from its pinned parent, with fresh local optimizer state.

The example ratio is illustrative. The scheduler computes how many pairs
fit by estimating each worker's completion time:

```text
ready time + checkpoint fetch on cache miss + training time
           + encoding time + payload bytes / effective uplink bytes per second
```

The estimated pair finish is the later of its two completion times. Each
time a pair is reserved, both workers' schedules are updated before the
next reservation. Size a task in whole optimizer steps, within a configured
range, and use the same size on both copies. Prefer a compatible pair on the
current numerical profile, then the pairing with the earliest estimated
finish. Use recent measurements by model and precision, with conservative
estimates for workers who have yet to finish a task. On the worker, start
with one active training attempt per GPU. Fetching the same parent from the
local cache can shorten later tasks on that GPU.

For the H100/RTX 3060 pilot, use shared FP32 training as in the existing
cross-generation fallback. Record GPU model, compute capability, PyTorch
version, and effective precision for each comparison. Calibrate mixed-GPU
BF16 separately before admitting it. Since dense NVFP4 payload size changes
little with the number of local steps, reserve upload time before choosing
the task size.

## Task lifecycle and verification

1. **Assign.** Pin the task before issuing independent producer and verifier
   leases. Existing heartbeats report progress and detect expired attempts.
2. **Receive.** Validate the lease and task identity, parent and packet
   digests, tensor layout, finite decoded values, and reported step and token
   counts. A duplicate finalize returns the recorded receipt. An expired
   or superseded lease cannot replace a stored result.
3. **Compare.** When both packets arrive, decode them and compare the entire
   two deltas. Record cosine, norm ratio, hardware profiles, and assignment
   settings. Start with **0.95 cosine as a triage threshold**. Valid packets
   scoring below it go to a compatible independent replay while the
   deadline and parent age allow. Record norm ratio during the pilot so a
   separate threshold can be calibrated with cross-device data.
4. **Resolve.** A replay agreeing with the producer makes its delta eligible
   for aggregation. If a replay agrees with the original verifier alone,
   record the producer disagreement and exclude that task from this batch.
   If no independent comparison resolves the discrepancy before the
   deadline, expire the task. A missed upload only reschedules that copy.
   A disagreement affects the task's disposition, with any account action
   handled separately.
5. **Commit.** Only verified tasks can enter aggregation. Mark their
   canonical deltas consumed in the same commit that advances the global
   checkpoint.

The 0.95 value is a starting point for the replay policy. On a single RTX
3060, the minimum cosine for FP32 versus a decoded BF16/NVFP4 matched replay
was 0.99245 across gradients and 1-, 4-, and 16-step deltas. All 36 matched
comparisons passed 0.95 and all 36 different-batch controls failed it. The
measurement referenced here used a raw FP32 result and a decoded NVFP4
result. The server should log its actual comparison profile. Results and
commands are in the Research repo's `n2n_vs_relora/REVERIFICATION12.md`.

## Aggregation and restart

An outer update has a target verified-token budget, a configured minimum
verified-token budget and task count, and a deadline. Commit when the
target and task minimum are met. At the deadline, commit only if both
minimums are met. Otherwise keep the current parent and apply the retry
policy. Schedule replacement copies against the same task identity. If
the coordinator has to reissue its data as a new task on a newer parent,
retire the old task before issuing a replacement so both cannot contribute
the same data allocation.

Use verified tokens to weight the canonical deltas and normalize by total
effective weight. With worker deltas defined as `endpoint - task_parent`,
the input to the outer optimizer is the negative weighted mean.

For the first experiment, compare two policies on the same delivery trace:

| Policy | Eligible verified deltas | Relative weight |
|---|---|---|
| Fresh only | Parent is the current commit | Valid tokens |
| Bounded decay | Parent is at most two committed outer updates behind | Valid tokens divided by `1 + lag` |

For both policies require at least one fresh contribution in an update.
Measure lag in committed outer updates between the task's pinned parent and
the current parent at aggregation. Accept only parents on the current run's
active commit lineage. Compare replay candidates against the task's original
parent in either policy. The Research pilot recovered 32,768 tokens per seed
with decay, with the same modeled time and upload to CE 7.00. Its
single-GPU trace is documented in `n2n_vs_relora/MULOCO_STALE12.md`.

Stage new weights, outer optimizer state, accepted task IDs, and the data
cursor together before publishing a new parent. Publish with one conditional
update against the expected parent ID. After restart, recover the committed
parent and its state before accepting new work. An identical submission
can retrieve its receipt after restart without applying a delta twice.

Rollback is a follow-up. The proposed commit contents give recovery an
explicit version of the weights, optimizer state, and training ledger.
When rollback is introduced, issue a new commit identity and retire leases
on the abandoned lineage before work resumes.

## Integration and pilot checks

| Component | Existing code to start from | Proposed change |
|---|---|---|
| Linux CLI worker | `client.py` headless loop, heartbeat, weight cache and chunked uploader | Read the pinned task profile, run Muon plus AdamW, encode dense NVFP4 and submit under an attempt ID |
| Coordinator | `server.py` pool compatibility, task payload, rescue and upload finalization | Add flexible scheduling and separate task and attempt state while retaining the existing Duo mode |
| Persistence | `orchestrator/scheduling.py`, `submission.py`, `verification.py`, `publication.py`, and `state.py` | Persist task leases, receipts, verification verdicts and commit membership |
| Research | 12M MuLoCo and reverification scripts | Replay identical arrival traces, then benchmark a real mixed-GPU link |

Start by reproducing one complete Duo-equivalent task in the new mode.
Then compare fixed Duo and flexible scheduling at the same model, precision
profile, codec, hardware and unique-token budget. Check that a duplicated
finalize after restart counts once, an expired verifier can be replaced, a
replay disagreement holds only its task, and an update cannot use a task
from an abandoned parent. Evaluate fresh-only and bounded decay on paired
arrival traces before comparing time to target CE on real links.

Report verified unique tokens per second, time and bytes to the same
validation CE, verification compute and traffic, worker wait time, expired
work, and replay score distributions for each hardware combination. The
H100/RTX 3060 fan-out and production verification thresholds remain pilot
parameters.
