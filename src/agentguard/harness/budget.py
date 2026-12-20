"""单线程调用配对。每次尝试均耗一步，拒绝保持原有故障计数。"""

from time import monotonic

from agentguard.hooks.circuit_breaker import CircuitBreaker


class Blocked(RuntimeError):
    pass


class RunBudget:
    def __init__(self, clock=monotonic, limit=12, seconds=180.0, faults=3):
        self.clock = clock
        self.limit = limit
        self.deadline = clock() + seconds
        self.steps = 0
        self.busy = False
        self.breaker = CircuitBreaker(faults)

    @property
    def remaining(self):
        return max(0.0, self.deadline - self.clock())

    def check(self):
        if self.busy:
            raise Blocked("busy")
        if self.breaker.open:
            raise Blocked("circuit")
        if self.steps >= self.limit:
            raise Blocked("steps")
        if not self.remaining:
            raise Blocked("time")

    def begin(self):
        self.check()
        self.steps += 1
        self.busy = True

    def finish(self, status):
        if not self.busy:
            raise Blocked("idle")
        self.breaker.observe(status)
        self.busy = False
