"""Task and round indexes. Callers hold pool_lock for tasks, shard_lock for tickets and rounds."""

from dataclasses import dataclass, field

TASK_TTL_S = 72 * 3600


@dataclass
class TaskState:
    db: dict = field(default_factory=lambda: {"tasks": {}, "pendingSubmissions": {}, "shardMeta": {}})
    round_state: dict = field(default_factory=dict)
    task_tickets: dict = field(default_factory=dict)
    tickets_by_task: dict = field(default_factory=dict)

    def reset(self, now, round_no=1):
        """Fresh run or boot only. Keep aliases and configured duration intact."""
        for index in self.db.values():
            index.clear()
        self.task_tickets.clear()
        self.tickets_by_task.clear()
        duration = self.round_state.get("round_duration_hours", 4.0)
        # Status handlers can read individual keys without taking shard_lock.
        self.round_state.update(current_round=round_no, round_start_time=now,
                                round_duration_hours=duration, participating_clients={},
                                aggregations_this_round=0, last_aggregation_time=0,
                                pending_deltas=[], is_aggregating=False, force_end_at=None)

    def restore_round(self, rnd):
        self.reset(rnd.started_at, rnd.round)
        self.round_state.update(round_duration_hours=rnd.duration_hours,
                                last_aggregation_time=rnd.last_aggregation_at,
                                force_end_at=rnd.force_end_at,
                                participating_clients=dict(rnd.participating))

    def register(self, pool, config, created_at):
        """Use the same task fields on activation and recovery from older pool records."""
        pid = pool["pool_id"]
        task = {
            "poolId": pid, "shardId": pid, "chunkIdx": pool["chunk_idx"],
            "round": self.round_state["current_round"], "createdAt": int(created_at * 1000),
            "poolClients": list(pool["clients"]), "targetSeed": pool["target_seed"],
            "targetLocalSteps": pool["target_steps"] or config["TARGET_LOCAL_STEPS"],
            "targetBatchSize": config["TARGET_BATCH_SIZE"],
            "targetAccumSteps": config["TARGET_ACCUM_STEPS"],
            "targetAutocast": pool["target_autocast"] or config["TARGET_AUTOCAST"],
            "targetOptimizer": pool["target_optimizer"] or config["TARGET_OPTIMIZER"],
            "targetLr": pool["target_lr"], "targetWarmupSteps": pool["target_warmup_steps"],
        }
        if "base_step" in pool:
            task["baseStep"] = pool["base_step"]
        self.db["tasks"][pool["task_id"]] = task

    def remember(self, client, task_id, ticket, now):
        # A re-poll replaces the latest ticket while a prior upload can still be in flight.
        cache = self.tickets_by_task
        cache[(client, task_id)] = ticket
        if len(cache) > 5000:
            for key, saved in list(cache.items()):
                if saved.expires_at < now:
                    del cache[key]
            if len(cache) > 5000:
                for key in sorted(cache, key=lambda k: cache[k].expires_at)[:1000]:
                    del cache[key]

    def ticket_for(self, client, task_id, now):
        key = (client, task_id)
        ticket = self.tickets_by_task.get(key)
        if ticket is not None and ticket.expires_at < now:
            del self.tickets_by_task[key]
            return None
        return ticket

    def restore_tickets(self, tickets, assignments, now):
        """Only outstanding assignments in the restored round should suppress reissue."""
        for client, ticket in tickets.items():
            if (ticket.round != self.round_state["current_round"] or ticket.consumed
                    or ticket.expires_at <= now):
                continue
            meta = self.db["tasks"].get(ticket.task_id)
            if not meta or meta["poolId"] != assignments.get(client):
                continue
            if ticket.pool_id is not None and ticket.pool_id != meta["poolId"]:
                continue
            self.task_tickets[client] = {
                "taskId": ticket.task_id, "createdAt": ticket.created_at, "round": ticket.round,
                "expiresAt": ticket.expires_at, "ticketId": ticket.ticket_id,
                "signature": ticket.signature, "publicKey": ticket.public_key,
            }
            self.remember(client, ticket.task_id, ticket, now)

    def expire(self, now, shard_timeout_s):
        """Return removed task metadata for matching pool cleanup under the same locks."""
        now_ms = int(now * 1000)
        tasks = self.db["tasks"]
        expired = {tid: meta for tid, meta in tasks.items()
                   if now_ms - meta.get("createdAt", now_ms) > TASK_TTL_S * 1000}
        for tid in expired:
            del tasks[tid]
        for key, ticket in list(self.tickets_by_task.items()):
            if key[1] in expired or ticket.expires_at < now:
                del self.tickets_by_task[key]
        for client, ticket in list(self.task_tickets.items()):
            if ticket.get("taskId") in expired or now - ticket.get("createdAt", now) > TASK_TTL_S:
                del self.task_tickets[client]
        before = len(self.db["shardMeta"])
        for sid, meta in list(self.db["shardMeta"].items()):
            if now_ms - meta.get("createdAt", 0) > shard_timeout_s * 1000:
                del self.db["shardMeta"][sid]
                self.db["pendingSubmissions"].pop(sid, None)
        return expired, before - len(self.db["shardMeta"])
