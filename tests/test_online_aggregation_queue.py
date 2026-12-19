"""The in-memory FIFO can run without a coordinator or database."""

import pytest

from coordinator.state.aggregation import OnlineAggregationQueue


def test_restore_and_live_append_share_one_fifo():
    queue = OnlineAggregationQueue()
    entries = [{"pool_id": pid} for pid in ("z", "a", "a", "c")]
    queue.extend(entries[:3])
    queue.append(entries[3])
    assert len(queue) == 4
    assert queue.take_batch(2) == entries[:2]
    assert len(queue) == 2
    assert queue.take_batch(8) == entries[2:]
    assert queue.take_batch(8) == []
    assert len(queue) == 0


@pytest.mark.parametrize("limit", [0, -1])
def test_invalid_limit_leaves_waiting_entries_intact(limit):
    queue = OnlineAggregationQueue()
    entry = {"pool_id": "p"}
    queue.append(entry)
    with pytest.raises(ValueError):
        queue.take_batch(limit)
    assert queue.take_batch(1) == [entry]
