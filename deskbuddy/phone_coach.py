"""Optional phone-presence reminders and bounded focus check-in motion.

Uses fresh, distinct camera observations. It does not classify cognitive attention.
Every returned Motion still passes the application's motor/sensor safety controller.
"""
import math
from .motors import Motion, STOP


class PhoneCoach:
    SETTLE_SECONDS = 0.8
    TURN_DELAY = 1.0
    TURN_COOLDOWN = 3.0

    def __init__(self, config):
        self.config = config
        self.enabled = False
        self.allow_approach = False
        self.snooze_until = 0.0
        self.last_nudge = -math.inf
        self.nudges = 0
        self.first_phone = self.last_phone = self.last_frame = None
        self.frames = 0
        self.off_center_since = None
        self.turn_until = self.approach_until = 0.0
        self.last_turn = -math.inf
        self.focusing = self.paused = False
        self.status, self.message = 'off', 'Phone-use reminders are off.'
        self.motion_status = 'Parked'

    def clear_evidence(self):
        self.first_phone = self.last_phone = None
        self.frames = 0

    def cancel_motion(self):
        self.turn_until = self.approach_until = 0.0
        self.off_center_since = None
        self.motion_status = 'Parked'

    def active(self, now):
        return self.enabled and self.focusing and not self.paused and now >= self.snooze_until

    def fresh_target(self, person, now):
        return (person.valid and person.detected and person.fresh and math.isfinite(person.x)
                and (person.kind != "person" or person.width >= self.config.presence_min_width)
                and 0 <= now-person.timestamp <= self.config.camera_timeout)

    def update(self, person, *, focusing, paused, now, last_motion=-math.inf, blocked=False):
        self.focusing, self.paused = focusing, paused
        if not self.enabled:
            status, message = 'off', 'Phone-use reminders are off.'
        elif not focusing:
            status, message = 'standby', 'Phone-use reminders run only during focus.'
        elif paused:
            status, message = 'paused', 'Focus is paused; check-ins are paused too.'
        elif now < self.snooze_until:
            status, message = 'snoozed', 'Phone-use check-ins snoozed for five minutes.'
        elif blocked:
            status, message = 'blocked', 'Safety is not ready; phone check-ins are suspended.'
        elif not self.fresh_target(person, now):
            status, message = 'unknown', 'No fresh person detection; phone assessment is suspended.'
        elif now-last_motion < self.SETTLE_SECONDS or person.timestamp < last_motion+self.SETTLE_SECONDS:
            status, message = 'settling', 'Waiting for a clear frame after movement.'
        elif abs(person.x) > self.config.center_deadband:
            status, message = 'centering', 'Keeping the person in view before assessing phone presence.'
        elif person.phone_visible is None:
            status, message = 'unknown', 'Phone assessment needs one visible upper body and the person detector.'
        elif person.phone_visible and math.isfinite(person.phone_confidence) and person.phone_confidence >= self.config.phone_score:
            status, message = 'possible_phone', 'Possible phone near the person; waiting for sustained detections.'
        else:
            status, message = 'clear', 'No confident phone detection. This does not establish attention.'
        self.status, self.message = status, message
        if not self.active(now):
            self.cancel_motion()
        if status != 'possible_phone':
            self.clear_evidence()
            self.last_frame = person.timestamp
            return None
        if person.timestamp == self.last_frame:
            return None  # controller ticks cannot count a camera frame more than once
        if self.last_phone is None or person.timestamp-self.last_phone > self.config.camera_timeout:
            self.first_phone, self.frames = person.timestamp, 0
        self.last_frame = self.last_phone = person.timestamp
        self.frames += 1
        if (person.timestamp-self.first_phone >= self.config.phone_grace_seconds
                and self.frames >= self.config.phone_min_frames
                and now-self.last_nudge >= self.config.phone_cooldown_seconds):
            self.last_nudge = now
            self.nudges += 1
            if self.allow_approach:
                self.approach_until = now+self.config.phone_approach_seconds
            self.clear_evidence()
            self.status, self.message = 'reminded', 'Possible phone use: a gentle focus check-in was sent.'
            return 'Focus check-in: sustained phone detection near you.'
        return None

    def motion(self, person, reading, *, now, permitted):
        valid_range = (reading.valid and reading.distance_m is not None and math.isfinite(reading.distance_m)
                       and 0 <= now-reading.timestamp <= self.config.sensor_timeout
                       and self.config.near_m <= reading.distance_m <= self.config.max_range_m)
        if not self.active(now) or not permitted or not self.fresh_target(person, now) or person.phone_visible is None or not valid_range:
            self.cancel_motion()
            return STOP
        centered = abs(person.x) <= self.config.center_deadband
        approaching = self.allow_approach and now < self.approach_until
        if approaching and reading.distance_m <= max(self.config.near_m,self.config.follow_target_m):
            self.approach_until = 0.0
            approaching = False
        if approaching and centered:
            speed = min(0.3,self.config.forward_speed)
            self.motion_status = 'Brief check-in approach'
            return Motion(speed,speed)
        if centered:
            self.off_center_since = None
            self.turn_until = 0.0
        else:
            if self.off_center_since is None:
                self.off_center_since = now
            if (now-self.off_center_since >= self.TURN_DELAY and now-self.last_turn >= self.TURN_COOLDOWN):
                self.turn_until = now+min(0.6,self.config.auto_turn_seconds)
                self.last_turn = now
            if now < self.turn_until:
                speed = min(0.3,self.config.auto_turn_speed)
                speed *= (1 if person.x > 0 else -1) * (-1 if self.config.turn_invert else 1)
                self.motion_status = 'Turning to keep you in view'
                return Motion(speed,-speed)
        self.motion_status = 'Parked'
        return STOP

    def snapshot(self, now):
        return {'enabled':self.enabled,'allow_approach':self.allow_approach,'status':self.status,
                'message':self.message,'nudges':self.nudges,'frames':self.frames,
                'observed_seconds':max(0.0,self.last_phone-self.first_phone) if self.first_phone is not None else 0.0,
                'grace_seconds':self.config.phone_grace_seconds,'cooldown_seconds':self.config.phone_cooldown_seconds,
                'snooze_seconds':max(0.0,self.snooze_until-now),'motion':self.motion_status}
