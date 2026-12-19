"""Task state boundary cases without starting the coordinator."""

from types import SimpleNamespace

from coordinator.state.tasks import TASK_TTL_S, TaskState


def test_task_and_shard_expiry_use_distinct_timeouts_and_keep_boundary():
    state = TaskState()
    db = state.db
    now = TASK_TTL_S + 100
    db["tasks"]["t"] = {"createdAt": 100_000}
    db["shardMeta"]["s"] = {"createdAt": (now - 60) * 1000}
    db["pendingSubmissions"]["s"] = ["submission"]
    assert state.expire(now, 60) == ({}, 0)
    assert db["pendingSubmissions"]["s"] == ["submission"]
    expired, count = state.expire(now + 1, 60)
    assert set(expired) == {"t"} and count == 1
    assert not any(db.values())


def test_ticket_for_previous_upload_survives_repoll_until_its_own_expiry():
    state = TaskState()
    old = SimpleNamespace(expires_at=50)
    new = SimpleNamespace(expires_at=100)
    state.remember("c", "old", old, 1)
    state.remember("c", "new", new, 2)
    assert state.ticket_for("c", "old", 49) is old
    assert state.ticket_for("c", "old", 51) is None
    assert state.ticket_for("c", "new", 51) is new


def test_restore_rejects_expired_ticket_even_for_an_assigned_member():
    state = TaskState()
    state.reset(10, 3)
    state.db["tasks"]["t"] = {"poolId": "p"}
    ticket = SimpleNamespace(round=3, task_id="t", pool_id="p", consumed=False, expires_at=20)
    state.restore_tickets({"c": ticket}, {"c": "p"}, 20)
    assert not state.task_tickets and not state.tickets_by_task
