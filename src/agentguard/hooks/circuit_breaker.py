from dataclasses import dataclass


@dataclass
class CircuitBreaker:
    threshold: int = 3
    streak: int = 0

    @property
    def open(self):
        return self.streak >= self.threshold

    def observe(self, status):
        if status == "fault":
            self.streak += 1
        elif status in ("ok", "tests"):
            self.streak = 0
        elif status != "denied":
            raise ValueError("未知执行结果")
