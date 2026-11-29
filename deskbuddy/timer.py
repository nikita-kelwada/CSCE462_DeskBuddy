"""Monotonic, nonblocking timers; injectable timestamps make tests deterministic."""
from dataclasses import dataclass


@dataclass
class Countdown:
    deadline: float | None = None
    paused_remaining: float | None = None
    total_seconds: float = 0.0

    def start(self, seconds, now):
        self.paused_remaining = None
        self.total_seconds = seconds
        self.deadline = now + seconds

    def cancel(self):
        self.deadline = None
        self.paused_remaining = None
        self.total_seconds = 0.0

    def pause(self, now):
        if self.deadline is not None:
            self.paused_remaining = self.remaining(now)
            self.deadline = None

    def resume(self, now):
        if self.paused_remaining is not None:
            self.deadline = now + self.paused_remaining
            self.paused_remaining = None

    def remaining(self, now):
        if self.paused_remaining is not None:
            return self.paused_remaining
        return 0.0 if self.deadline is None else max(0.0, self.deadline - now)

    def expired(self, now):
        return self.deadline is not None and now >= self.deadline
