"""Pool membership indexes. Callers serialize mutations with pool_lock."""

from dataclasses import dataclass, field


@dataclass
class PoolState:
    pools: dict = field(default_factory=dict)
    client_pool_map: dict = field(default_factory=dict)
    ready_pools: list = field(default_factory=list)
    waiters: dict = field(default_factory=dict)

    def clear(self):
        self.pools.clear()
        self.client_pool_map.clear()
        self.ready_pools.clear()
        self.waiters.clear()

    def restore(self, view, deltas, active_clients, now, legacy_lr):
        pool = {
            "pool_id": view.pool_id, "clients": list(view.clients),
            "hardware_sig": tuple(view.hardware_sig), "status": view.status,
            "created_at": view.created_at, "last_activity": view.last_activity,
            "chunk_idx": view.chunk_idx, "task_id": view.task_id,
            "target_seed": view.target_seed, "target_autocast": view.target_autocast,
            "target_optimizer": view.target_optimizer, "target_steps": view.target_steps,
            "target_lr": view.target_lr if view.target_lr is not None else legacy_lr,
            "target_warmup_steps": int(view.target_warmup_steps or 0),
            "base_step": view.base_step, "weight_step": view.weight_step,
            "restored": True, "round": view.round, "deltas": dict(deltas), "power": view.power,
        }
        if view.activated_at:
            pool["activated_at"] = view.activated_at
        pid = pool["pool_id"]
        self.pools[pid] = pool
        for client in pool["clients"]:
            # Nobody could poll during downtime. Give members a full timeout to return.
            active_clients[client] = now
            if client not in pool["deltas"]:
                self.client_pool_map[client] = pid
        return pool

    def take_rescue_seat(self, pool, client, solo, now):
        removed = None
        if solo is not None and solo is not pool:
            if client in solo["clients"]:
                solo["clients"].remove(client)
            if not solo["clients"]:
                removed = solo["pool_id"]
                self.pools.pop(removed, None)
        pool["clients"].append(client)
        pool["last_activity"] = now
        self.client_pool_map[client] = pool["pool_id"]
        pool["rescue"].update(open=False, by=client, taken_at=now)
        self.waiters.pop(client, None)
        return removed

    def expire_tasks(self, expired):
        """Detach stale assignments. Hand submitted work back to the completion path."""
        removed, completing = [], []
        for tid, meta in expired.items():
            pid = meta.get("poolId")
            pool = self.pools.get(pid)
            if not pool or pool.get("task_id") != tid or pool["status"] != "training":
                continue
            for client in pool["clients"]:
                if self.client_pool_map.get(client) == pid:
                    del self.client_pool_map[client]
            if pool["deltas"]:
                pool["status"] = "completing"
                completing.append(pool)
            else:
                del self.pools[pid]
                removed.append(pid)
        return removed, completing
