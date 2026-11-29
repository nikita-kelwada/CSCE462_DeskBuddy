"""Bounded camera-guided facing for a large, mostly stationary desk robot.

No distance/angle promises are made without encoders and physical calibration.
"""
import math
from .motors import Motion, STOP


class FacingController:
    def __init__(self, config):
        self.config = config
        self.enabled = config.autonomy_enabled
        self.until = 0.0
        self.last_started = -math.inf
        self.reason = 'Autonomous facing is off' if not self.enabled else 'Waiting for a cue'
        self.trigger = None

    def cancel(self, reason='Parked'):
        self.until = 0.0
        self.reason = reason
        self.trigger = None

    def request(self, trigger, now, *, explicit=False):
        if not self.enabled and not explicit:
            return False
        if not explicit and now - self.last_started < self.config.auto_turn_cooldown:   # button: no wait
            self.reason = 'Waiting between facing turns'
            return False
        self.last_started = now
        self.until = now + self.config.auto_turn_seconds
        self.trigger = trigger
        self.reason = f'Facing cue: {trigger}'
        return True

    def update(self, person, reading, now, *, permitted):
        if self.until == 0:
            return STOP
        if not permitted:
            self.cancel('Movement blocked or manually controlled')
            return STOP
        if now >= self.until:
            self.cancel('Facing time limit reached; parked')
            return STOP
        if (not person.valid or not person.detected or not math.isfinite(person.x)
                or not 0 <= now - person.timestamp <= self.config.camera_timeout):
            self.cancel('No fresh target; parked')
            return STOP
        if (not reading.valid or reading.distance_m is None or not math.isfinite(reading.distance_m)
                or not 0 <= now - reading.timestamp <= self.config.sensor_timeout
                or not self.config.near_m <= reading.distance_m <= self.config.max_range_m):
            self.cancel('Range not clear; parked')
            return STOP
        if abs(person.x) <= self.config.center_deadband:
            self.cancel('Facing you; parked')
            return STOP
        # Match the existing tracking convention; wheel signs require commissioning.
        speed = self.config.auto_turn_speed if person.x > 0 else -self.config.auto_turn_speed
        return Motion(speed, -speed)

    def snapshot(self, now):
        return {'enabled': self.enabled, 'active': now < self.until, 'reason': self.reason,
                'trigger': self.trigger, 'remaining': max(0, self.until - now),
                'max_turn_seconds': self.config.auto_turn_seconds}
