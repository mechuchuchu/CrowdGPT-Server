"""Upload lifetime across request, worker and cleanup boundaries."""
import asyncio
import os
import threading
from types import SimpleNamespace

import pytest
import server


UID = "a" * 32


@pytest.fixture
def session(tmp_path, monkeypatch):
    monkeypatch.setattr(server, "UPLOAD_DIR", tmp_path)
    monkeypatch.setattr(server, "ORCH", None)
    monkeypatch.setattr(server, "get_client_key", lambda request: "client")
    monkeypatch.setattr(server, "get_client_ip", lambda request: "127.0.0.1")
    directory = tmp_path / UID
    directory.mkdir()
    up = dict(dir=directory, status="open", chunks=1, received=set(), client_key="client",
              last_activity=0, object_key="key", checksum="a" * 64, meta={})
    monkeypatch.setitem(server._active_uploads, UID, up)
    try:
        yield up
    finally:
        server._FINALIZE_RESULTS.pop(UID, None)


def test_cleanup_preserves_live_and_assembled_files(session, tmp_path):
    session["status"] = "finalizing"
    assembled = tmp_path / f"{UID}_compressed.bin.gz"
    assembled.touch()
    orphan = tmp_path / "orphan"
    orphan.mkdir()
    for path in (session["dir"], assembled, orphan):
        os.utime(path, (1, 1))
    server._cleanup_expired_uploads()
    assert session["dir"].exists() and assembled.exists()
    assert not orphan.exists()
    session["status"] = "open"
    server._cleanup_expired_uploads()
    assert UID not in server._active_uploads
    assert not session["dir"].exists() and not assembled.exists()


def test_missing_chunks_can_retry(session):
    for _ in range(2):
        server._start_async_finalize(None, {}, UID)
        # Join the worker before checking the state or restoring the fixture.
        for worker in threading.enumerate():
            if worker.name == f"crowd-finalize-{UID[:8]}":
                worker.join(5)
        assert server._FINALIZE_RESULTS[UID]["error_status"] == 400
        assert session["status"] == "open"


def test_sync_object_claim_excludes_concurrent_finalize(session, monkeypatch):
    entered, resume = threading.Event(), threading.Event()

    def verify(*args):
        entered.set()
        resume.wait(5)
        return False

    monkeypatch.setattr(server, "OBJECT_STORE", SimpleNamespace(verify_file=verify))
    def finalize():
        with pytest.raises(server.HTTPException) as exc:
            server._finalize_upload(None, {"objectKey": "key"}, UID)
        return exc.value.status_code

    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(1) as pool:
        first = pool.submit(finalize)
        try:
            assert entered.wait(5)
            assert finalize() == 409
        finally:
            resume.set()
        assert first.result() == 400
    assert session["status"] == "open"


def test_cancelled_chunk_leaves_no_part(session, monkeypatch):
    monkeypatch.setattr(server, "_banned_reason", lambda request: None)
    session.update(chunk_size=8, bytes_received=0, chunk_sizes={}, total_bytes=8)

    async def stream():
        yield b"abc"
        raise asyncio.CancelledError

    with pytest.raises(asyncio.CancelledError):
        asyncio.run(server.submit_chunk(SimpleNamespace(stream=stream), UID, 0))
    assert not list(session["dir"].iterdir())
    assert session["status"] == "open" and not session["received"]


def test_restart_discards_partial_files_and_replays_durable_result(tmp_path, monkeypatch):
    from coordinator.runtime import CoordinatorRuntime
    from orchestrator import Orchestrator

    db = tmp_path / "uploads.sqlite"
    root = tmp_path / "uploads"
    root.mkdir()
    (root / UID).mkdir()
    (root / f"{UID}_compressed.bin.gz").touch()
    orch = Orchestrator.open(db)
    try:
        orch.submission.begin_upload("client", upload_id=UID, expected_bytes=1, chunk_size=1, chunks=1)
        orch.submission.complete_upload(UID, {"status": "success"})
    finally:
        orch.close()
    fresh = CoordinatorRuntime(0, 1).uploads
    fresh.clear_on_startup(root)
    assert not list(root.iterdir())
    assert not fresh.active and not fresh.results
    orch = Orchestrator.open(db)
    try:
        monkeypatch.setattr(server, "ORCH", orch)
        monkeypatch.setattr(server, "get_client_key", lambda request: request)
        assert server._finalize_status(UID, "client").status_code == 200
        assert server._finalize_status(UID, "other").status_code == 404
    finally:
        orch.close()


def test_spawn_failure_returns_slot_and_reopens(session, monkeypatch):
    def fail(worker):
        raise RuntimeError("no worker")

    monkeypatch.setattr(threading.Thread, "start", fail)
    slots = threading.BoundedSemaphore(1)
    monkeypatch.setattr(server._uploads, "async_slots", slots)
    with pytest.raises(server.HTTPException) as exc:
        server._start_async_finalize(None, {}, UID)
    assert exc.value.status_code == 503
    assert slots.acquire(blocking=False)
    assert UID not in server._FINALIZE_RESULTS and session["status"] == "open"


def test_purge_keeps_pending_and_recent_results():
    from coordinator.state.uploads import UploadState

    state = UploadState(1)
    state.results.update(pending=dict(done=False), success=dict(done=True, finished_at=1),
                         error=dict(done=False, error_status=400, finished_at=1),
                         recent=dict(done=True, finished_at=9))
    state.purge_results(10, 5)
    assert set(state.results) == {"pending", "recent"}


def test_late_chunk_cannot_overwrite_claimed_part(session, monkeypatch):
    monkeypatch.setattr(server, "_banned_reason", lambda request: None)
    session.update(chunk_size=8, bytes_received=3, chunk_sizes={0: 3}, total_bytes=8, received={0})
    part = session["dir"] / "part_000000.bin"
    part.write_bytes(b"old")

    async def stream():
        yield b"new"
        with server.uploads_lock:
            server._uploads.claim(UID, session)

    with pytest.raises(server.HTTPException) as exc:
        asyncio.run(server.submit_chunk(SimpleNamespace(stream=stream, headers={}), UID, 0))
    assert exc.value.status_code == 409
    assert part.read_bytes() == b"old"
    assert list(session["dir"].iterdir()) == [part]


def test_concurrent_chunk_retry_keeps_first_completed_part(session, monkeypatch):
    monkeypatch.setattr(server, "_banned_reason", lambda request: None)
    session.update(chunk_size=8, bytes_received=0, chunk_sizes={}, total_bytes=8)

    async def winner():
        yield b"abc"

    async def retry():
        yield b"a"
        req = SimpleNamespace(stream=winner, headers={})
        await server.submit_chunk(req, UID, 0)
        yield b"bc"

    req = SimpleNamespace(stream=retry, headers={})
    assert asyncio.run(server.submit_chunk(req, UID, 0))["duplicate"]
    assert session["bytes_received"] == 3 and session["writers"] == 0
    assert (session["dir"] / "part_000000.bin").read_bytes() == b"abc"


def test_ungranted_object_is_refused_before_storage_access(session, monkeypatch):
    monkeypatch.setattr(server, "OBJECT_STORE", object())
    with pytest.raises(server.HTTPException) as exc:
        server._finalize_upload(None, {"objectKey": "other"}, UID)
    assert exc.value.status_code == 400
    assert exc.value.detail == {"reason": "object_key_mismatch"}
    assert session["status"] == "open"


def test_assembly_failure_keeps_parts_for_retry(session, tmp_path, monkeypatch):
    import hashlib
    part = session["dir"] / "part_000000.bin"
    part.write_bytes(b"abc")
    session.update(received={0}, total_bytes=3)
    calls = []

    def process(path, *args, **kwargs):
        with open(path, "rb") as assembled:
            calls.append(assembled.read())
        return {"status": "success"}

    monkeypatch.setattr(server, "_guarded_process", process)
    with pytest.raises(server.HTTPException) as error:
        server._finalize_upload(None, {}, UID)
    assert error.value.detail == "Checksum mismatch"
    assert not calls and session["status"] == "open"
    assert part.exists() and not (tmp_path / f"{UID}_compressed.bin.gz").exists()
    session["checksum"] = hashlib.sha256(b"abc").hexdigest()
    assert server._finalize_upload(None, {}, UID) == {"status": "success"}
    assert calls == [b"abc"]
    assert not part.exists() and UID not in server._active_uploads


@pytest.mark.parametrize("limit,total,detail", [
    (3, 6, "Chunk larger than declared chunkSize"),
    (4, 5, "Upload larger than declared totalBytes"),
])
def test_declared_limits_preserve_previous_part(session, monkeypatch, limit, total, detail):
    monkeypatch.setattr(server, "_banned_reason", lambda request: None)
    session.update(chunks=2, chunk_size=limit, total_bytes=total, bytes_received=3,
                   received={0}, chunk_sizes={0: 3})
    part = session["dir"] / "part_000000.bin"
    part.write_bytes(b"old")

    async def stream():
        yield b"a"
        yield b"bcd"

    request = SimpleNamespace(stream=stream, headers={})
    with pytest.raises(server.HTTPException) as exc:
        asyncio.run(server.submit_chunk(request, UID, 1))
    assert (exc.value.status_code, exc.value.detail) == (413, detail)
    assert session["bytes_received"] == 3 and session["writers"] == 0
    assert session["received"] == {0} and session["chunk_sizes"] == {0: 3}
    assert list(session["dir"].iterdir()) == [part]
    assert part.read_bytes() == b"old"
