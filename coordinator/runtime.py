"""Construct coordinator state once per server process, without starting services."""

from .state.aggregation import DeltaPins, OnlineAggregationQueue
from .state.pools import PoolState
from .state.tasks import TaskState
from .state.uploads import UploadState
from .state.weights import WeightState


class CoordinatorRuntime:
    def __init__(self, now, max_uploads):
        self.tasks = TaskState()
        self.tasks.reset(now)
        self.pools = PoolState()
        self.weights = WeightState()
        self.queue = OnlineAggregationQueue()
        self.pins = DeltaPins()
        self.uploads = UploadState(max_uploads)
