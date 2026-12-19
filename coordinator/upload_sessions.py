"""Chunk transfer and finalization rules shared by the submission routes."""
import hashlib
import os
import time
import uuid
from contextlib import contextmanager

from fastapi import HTTPException


def register(state, root, meta, client_key, client_ip, user_uuid):
    uid = uuid.uuid4().hex
    directory = root / uid
    directory.mkdir(parents=True)
    now = time.time()
    with state.lock:
        state.active[uid] = {
            "dir": directory, "created": now, "last_activity": now, "status": "open",
            "client_key": client_key, "client_ip": client_ip, "user_uuid": user_uuid,
            "chunks": meta["chunks"], "chunk_size": meta["chunkSize"],
            "total_bytes": meta["totalBytes"], "checksum": meta["checksum"],
            "meta": meta, "received": set(), "chunk_sizes": {}, "bytes_received": 0,
        }
    return uid


def _require_open(state, uid, up):
    if up is None or state.active.get(uid) is not up:
        raise HTTPException(404, "Unknown uploadId")
    if up.get("status") != "open":
        raise HTTPException(409, "Upload not open")


@contextmanager
def chunk_writer(state, uid, index, check_owner):
    """Pin the directory during streaming without holding the registry lock."""
    with state.lock:
        up = state.active.get(uid)
        _require_open(state, uid, up)
        if not 0 <= index < up["chunks"]:
            raise HTTPException(400, "Chunk out of range")
        check_owner(up)
        path = up["dir"] / f"part_{index:06d}.{uuid.uuid4().hex}.tmp"
        received = index in up["received"]
        up["last_activity"] = time.time()
        up["writers"] = up.get("writers", 0) + 1
    try:
        yield up, path, received
    finally:
        with state.lock:
            up["writers"] -= 1
        try:
            path.unlink(missing_ok=True)
        except OSError:
            pass


def publish_chunk(state, uid, up, index, path, size, was_received):
    """Publish a complete part and update accounting in one critical section."""
    with state.lock:
        _require_open(state, uid, up)
        sizes = up["chunk_sizes"]
        duplicate = not was_received and index in up["received"] and sizes[index] == size
        if not duplicate:
            total = up["bytes_received"] - sizes.get(index, 0) + size
            if total > up["total_bytes"]:
                raise HTTPException(413, "Upload larger than declared totalBytes")
            os.replace(path, up["dir"] / f"part_{index:06d}.bin")
            sizes[index] = size
            up["bytes_received"] = total
            up["received"].add(index)
            up["last_activity"] = time.time()
        result = {"ok": True, "index": index, "size": size,
                  "receivedChunks": len(up["received"]), "totalChunks": up["chunks"]}
        if duplicate:
            result["duplicate"] = True
        return result


def claim_finalize(state, uid, up, *, background=False, observed=None):
    """After the owner check, only one retry may replace the observed result."""
    with state.lock:
        if background:
            if state.results.get(uid) is not observed:
                return False
            if state.active.get(uid) is up and up.get("status") == "finalizing":
                return False
        _require_open(state, uid, up)
        if not state.claim(uid, up, background=background):
            raise HTTPException(503, "Server busy", headers={"Retry-After": "30"})
        return True


@contextmanager
def assembled_upload(root, uid, up):
    """The caller holds the finalize claim. Keep parts available on failure."""
    if len(up["received"]) != up["chunks"]:
        raise HTTPException(400, "Missing chunks")
    path = root / f"{uid}_compressed.bin.gz"
    try:
        digest = hashlib.sha256()
        total = 0
        with path.open("wb") as out:
            for index in range(up["chunks"]):
                part = up["dir"] / f"part_{index:06d}.bin"
                if not part.exists():
                    raise HTTPException(400, f"Missing chunk {index}")
                with part.open("rb") as source:
                    while block := source.read(4 * 1024 * 1024):
                        total += len(block)
                        if total > up["total_bytes"]:
                            raise HTTPException(400, "Too large")
                        out.write(block)
                        digest.update(block)
        if total != up["total_bytes"]:
            raise HTTPException(400, "Size mismatch")
        if digest.hexdigest() != up["checksum"]:
            raise HTTPException(400, "Checksum mismatch")
        yield str(path)
    finally:
        try:
            path.unlink(missing_ok=True)
        except OSError:
            pass
