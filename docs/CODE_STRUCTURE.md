# Coordinator code structure

Start the application with `python server.py` or import `server:app` from
the repository root. Deploy the complete tree, including `coordinator/`.
The codec package is required even when the optional orchestrator is disabled.

## Submission path

| Stage | Owner | Responsibility |
| --- | --- | --- |
| Task assignment | `server.py` | `get_task`, `_matchmake` and `_build_task_payload` assign clients to pools and advertise task parameters. |
| Upload | `server.py` | Direct submissions and chunked uploads converge on `process_decompressed_payload`. |
| Dense values | [weights.py](../coordinator/codecs/weights.py) | Convert weights into BF16, FP16 or FP8 bytes and decode dense chunks, including FP32. |
| Engram Q4 | [engram.py](../coordinator/codecs/engram.py) | Compute row size and encode or decode a bounded set of rows. |
| Validation and commit | `server.py` | Validate format, sizes, finite values and membership. Record accepted submissions and manage temporary files. |
| Aggregation | `server.py`, `krum_stream.py`, `outer_step.py` | Queue eligible updates, combine deltas and update global weights. |
| Recovery | `server.py`, [orchestrator](ORCHESTRATOR_MODULES.md) | Persist records and restore coordinator state during startup. |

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

The application still owns the queues, files and locks. Preserve these
invariants when extracting upload or aggregation services.

- Acquire nested locks in the order `pool_lock`, `shard_lock`, `weights_lock`.
- Keep the before and after norm checks inside the same `_apply_lock` scope.
- Protect `_online_agg_queue` and `_inflight_agg_deltas` with `pool_lock`.
  Cleanup must preserve files until aggregation releases them.
- Keep checks for expired tasks and pool membership at the commit boundary.
  An earlier upload reservation cannot guarantee current membership.

## Verification

Run from an isolated checkout. Importing `server.py` can create local state.

```sh
python -m pytest -q tests/test_weight_codecs.py tests/test_engram_q4_and_guardrails.py
python -m pytest -q tests/test_upload_to_aggregation.py tests/test_aggregation_v2.py tests/test_sparse_delta.py tests/test_agg_queue_persistence.py
```

See [deployment](DEPLOYMENT.md) and [sparse delta storage](SPARSE_DELTAS.md)
for operational details.
