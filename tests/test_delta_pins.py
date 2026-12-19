from coordinator.state.aggregation import DeltaPins


def test_empty_batches_and_unknown_releases_are_harmless():
    pins = DeltaPins()
    for batch in (None, [], [{}], [{"deltas": []}]):
        pins.protect(batch)
        pins.release(batch)
    pins.release([{"deltas": [("unknown", 1)]}])
    assert not pins.snapshot()


def test_duplicate_paths_and_independent_owners(tmp_path):
    path = tmp_path / "delta.bin"
    first, second = DeltaPins(), DeltaPins()
    batch = [{"deltas": [(path, 0.5), (str(path), 0.5)]}]
    first.protect(batch)
    assert first.count(path) == 2
    assert second.count(path) == 0
    second.protect(batch)
    snapshot = first.snapshot()
    first.release(batch)
    assert not first.snapshot()
    assert snapshot == {str(path)}
    assert second.count(path) == 2
