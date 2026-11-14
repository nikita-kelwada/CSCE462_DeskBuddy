"""Monotonic, nonblocking timers; injectable timestamps make tests deterministic."""
from dataclasses import dataclass


@dataclass
class Countdown:
    deadline: float | None = None

    def start(self, seconds, now):
        self.deadline = now + seconds

    def cancel(self):
        self.deadline = None

    def remaining(self, now):
        return 0.0 if self.deadline is None else max(0.0, self.deadline - now)

    def expired(self, now):
        return self.deadline is not None and now >= self.deadline
