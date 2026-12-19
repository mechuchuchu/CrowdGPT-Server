"""Online aggregation queue and file references shared with round aggregation."""

from collections import deque


class OnlineAggregationQueue:
    """FIFO of waiting pools. Callers hold pool_lock for each operation.

    Taking a batch transfers the entries to the drainer. Their delta pins
    remain in effect until the drainer finishes persistence.
    """

    def __init__(self):
        self._waiting: deque[dict] = deque()

    def __len__(self) -> int:
        return len(self._waiting)

    def append(self, entry: dict) -> None:
        self._waiting.append(entry)

    def extend(self, entries) -> None:
        self._waiting.extend(entries)

    def take_batch(self, limit: int) -> list[dict]:
        if limit < 1:
            raise ValueError("batch limit must be positive")
        return [self._waiting.popleft() for _ in range(min(limit, len(self)))]

    def snapshot(self) -> list[dict]:
        """Return waiting entries in order without removing them."""
        return list(self._waiting)


def _paths(entries):
    for entry in entries or ():
        for item in entry.get("deltas", ()):
            yield str(item[0])


class DeltaPins:
    """Count every occurrence, including duplicate paths within a batch.

    Callers hold pool_lock so pinning and queue changes are atomic together.
    Cleanup takes a snapshot under that lock before scanning the filesystem.
    """

    def __init__(self):
        self._counts: dict[str, int] = {}

    def protect(self, entries) -> None:
        for path in _paths(entries):
            self._counts[path] = self._counts.get(path, 0) + 1

    def release(self, entries) -> None:
        for path in _paths(entries):
            remaining = self._counts.get(path, 0) - 1
            if remaining > 0:
                self._counts[path] = remaining
            else:
                self._counts.pop(path, None)

    def snapshot(self) -> set[str]:
        return set(self._counts)

    def count(self, path) -> int:
        return self._counts.get(str(path), 0)
