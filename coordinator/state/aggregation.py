"""File references held by queued and running aggregations."""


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
