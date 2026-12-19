"""Bounded submission framing and ownership of a validated delta."""
import json
import os
from dataclasses import dataclass


def read_header(stream, limit, init_meta=None):
    """Consume only the length-prefixed JSON object, leaving the base delta unread."""
    raw = stream.read(4)
    if len(raw) != 4:
        raise ValueError("Invalid payload")
    size = int.from_bytes(raw, "little")
    if size > limit:
        raise ValueError("Header too large")
    raw = stream.read(size)
    if len(raw) != size:
        raise ValueError("Incomplete JSON")
    try:
        body = json.loads(raw.decode("utf-8"))
    except (ValueError, RecursionError) as exc:
        raise ValueError("Invalid JSON") from exc
    if not isinstance(body, dict):
        raise ValueError("Invalid payload")
    if isinstance(body.get("taskId"), (list, dict)):
        raise ValueError("Invalid taskId")
    if init_meta:
        for key in ("taskId", "weightFormat", "hasEngram", "engramSparseCount"):
            if key in init_meta and body.get(key) != init_meta[key]:
                raise ValueError(f"Init mismatch: {key}")
        if "engramCodec" in init_meta:
            expected = str(init_meta["engramCodec"] or "bf16").strip().lower()
            if str(body.get("engramCodec") or "bf16").strip().lower() != expected:
                raise ValueError("Init mismatch: engramCodec")
    return body


@dataclass
class PreparedDelta:
    """No tensor references. The caller owns the file until the pool takes it."""
    path: str
    metadata: dict
    task: dict
    pool_id: str
    published: bool = False

    def discard_unpublished(self):
        if not self.published:
            try:
                os.unlink(self.path)
            except OSError:
                pass
