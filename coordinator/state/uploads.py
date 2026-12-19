"""Process-local upload sessions. Durable result replay stays with the orchestrator."""

import shutil
import threading
import time


class UploadState:
    def __init__(self, max_uploads):
        self.lock = threading.RLock()
        self.active = {}
        self.results = {}
        # Assembly can wait for processing, so the lanes need independent permits.
        self.processing_slots = threading.BoundedSemaphore(max(1, max_uploads))
        self.async_slots = threading.BoundedSemaphore(max(1, max_uploads))

    def claim(self, uid, up, *, background=False):
        """Caller holds lock and has checked identity, ownership and open status."""
        if background:
            if not self.async_slots.acquire(blocking=False):
                return False
            self.results[uid] = dict(done=False, owner_uuid=up.get("user_uuid"),
                                     owner_key=up.get("client_key"))
        else:
            self.results.pop(uid, None)  # retire a previous async error
        up.update(status="finalizing", last_activity=time.time())
        return True

    def finish(self, uid, completed, *, background=False, entry=None):
        """Publish outcome and release the claim together, including failed starts."""
        with self.lock:
            if background:
                pending = self.results.pop(uid)
                if entry is not None:
                    self.results[uid] = {**pending, **entry}
                self.async_slots.release()
            up = self.active.get(uid)
            if up is None:
                return
            if not completed:
                up.update(status="open", last_activity=time.time())
                return
            del self.active[uid]
        shutil.rmtree(up["dir"], ignore_errors=True)

    def purge_results(self, now, ttl):
        with self.lock:
            for uid, entry in list(self.results.items()):
                if entry.get("done") or entry.get("error_status") is not None:
                    if now - entry.get("finished_at", now) > ttl:
                        del self.results[uid]

    def cleanup(self, root, now, ttl):
        """Detach expired sessions under lock. Never sweep a live assembly by mtime."""
        expired = []
        with self.lock:
            for uid, up in list(self.active.items()):
                if up.get("status") == "finalizing" or up.get("writers"):
                    continue
                if now - up.get("last_activity", up.get("created", 0)) > ttl:
                    expired.append(self.active.pop(uid)["dir"])
            live = set(self.active)
        for directory in expired:
            shutil.rmtree(directory, ignore_errors=True)
        self._sweep(root, live, now - ttl)

    @staticmethod
    def clear_on_startup(root):
        """A fresh process cannot resume incomplete sessions."""
        UploadState._sweep(root, set(), None)

    @staticmethod
    def _sweep(root, live, cutoff):
        try:
            paths = list(root.iterdir())
        except OSError:
            return
        for path in paths:
            if path.name.removesuffix("_compressed.bin.gz") in live:
                continue
            try:
                if cutoff is not None and path.stat().st_mtime >= cutoff:
                    continue
                if path.is_dir():
                    shutil.rmtree(path, ignore_errors=True)
                else:
                    path.unlink(missing_ok=True)
            except OSError:
                continue
