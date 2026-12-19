"""Resident tensors and immutable download snapshots.

Serialize ring and reader changes with the server shard_lock.
Callers replace the resident tensors by reference and update them under weights_lock.
"""

import os
import threading
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Optional


@dataclass(eq=False)
class WeightState:
    model: object = None
    engram: object = None
    step: int = 0
    # Serialize snapshot builds with in-place updates, without tying up shard_lock.
    publication_lock: object = field(default_factory=threading.Lock, init=False, repr=False)
    current: Optional[dict] = None
    snapshots: dict = field(default_factory=dict)
    # Evicted disk snapshots may have multiple readers, even at the same step.
    _retired: dict = field(default_factory=dict)

    @contextmanager
    def updating(self, shard_lock):
        """Exclude new builds across every band, including norm checks and rollback."""
        with self.publication_lock:
            before = self.step
            try:
                yield
            finally:
                # A rejected step can have reloaded an older disk checkpoint.
                # The caller has released weights_lock before this cleanup.
                if self.step <= before:
                    with shard_lock:
                        self.clear()

    def select(self, target_step=None):
        if target_step is not None:
            pinned = self.snapshots.get(int(target_step))
            if pinned is not None:
                return pinned
        if self.current is not None and self.current["step"] == self.step:
            return self.current
        return None

    def acquire(self, snap):
        if not snap or snap.get("evicted") or not snap.get("model_path"):
            return False
        snap["refs"] += 1
        return True

    def release(self, snap):
        if not snap or not snap["refs"]:
            return
        snap["refs"] -= 1
        if not snap["refs"] and snap["evicted"]:
            self._retired.pop(id(snap), None)
            self._unlink(snap)

    @staticmethod
    def _unlink(snap):
        for key in ("model_path", "engram_path"):
            if snap.get(key):
                try:
                    os.unlink(snap[key])
                except OSError:
                    pass  # The orphan sweep can retry remaining files.
                snap[key] = None

    def live_paths(self):
        return {str(snap[key])
                for group in (self.snapshots, self._retired)
                for snap in group.values()
                for key in ("model_path", "engram_path") if snap.get(key)}

    def evict(self, step):
        snap = self.snapshots.pop(step)
        if self.current is snap:
            self.current = None
        snap["evicted"] = True
        if snap["refs"]:
            self._retired[id(snap)] = snap
        else:
            self._unlink(snap)

    def clear(self):
        """Invalidate every step on reset or reload, including same-step replacements."""
        for step in list(self.snapshots):
            self.evict(step)

    def drop_current(self, capacity):
        # Larger rings retain older bases for other members of the same pool.
        had_current = self.current is not None
        self.current = None
        if capacity <= 1 and self.snapshots:
            self.clear()
            return True
        return had_current

    def prepare(self, capacity):
        """Retire replaced steps before allocation. Return whether to reclaim memory."""
        if capacity <= 1 and self.snapshots:
            self.clear()
            return True
        for old in list(self.snapshots):
            if old >= self.step:
                self.evict(old)
        return False

    def publish(self, snap, capacity):
        self.current = self.snapshots[snap["step"]] = snap
        while len(self.snapshots) > capacity:
            self.evict(min(self.snapshots))
