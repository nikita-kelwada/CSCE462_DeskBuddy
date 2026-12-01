"""Optional phone-presence reminders and bounded focus check-in motion.

Uses fresh, distinct camera observations. It does not classify cognitive attention.
Every returned Motion still passes the application's motor/sensor safety controller.
"""
import math
from .motors import Motion, STOP


class PhoneCoach:
    SETTLE_SECONDS = 0.8

    def __init__(self, config):
        self.config = config
        self.enabled = False
        self.allow_approach = False
        self.snooze_until = 0.0
        self.last_nudge = -math.inf
        self.nudges = 0
        self.first_phone = self.last_phone = self.last_frame = None
        self.frames = 0
        self.phase = 'watching'
        self.followup_at = None
        self.quiet_until = self.ack_until = 0.0
        self.clear_since = self.last_clear = None
        self.episode_approached = False
        self.return_requested = False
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

    def reset_episode(self):
        self.clear_evidence()
        self.phase = 'watching'
        self.followup_at = None
        self.quiet_until = 0.0
        self.clear_since = self.last_clear = None
        self.episode_approached = False
        self.cancel_motion()

    def acknowledge(self, now):
        self.reset_episode()
        self.ack_until = now + self.config.phone_ack_seconds
        self.return_requested = True

    def _remind(self, now, *, followup):
        self.last_nudge = now
        self.nudges += 1
        if followup:
            self.phase = 'quiet'
            self.quiet_until = now + self.config.phone_cooldown_seconds
            if self.allow_approach and not self.episode_approached:
                self.approach_until = now + self.config.phone_approach_seconds
                self.episode_approached = True
            message = 'Focus follow-up: a phone is still being detected near you.'
        else:
            self.phase = 'followup'
            self.followup_at = now + self.config.phone_followup_seconds
            message = 'Focus check-in: sustained phone detection near you.'
        self.status, self.message = 'reminded', message
        return message

    def _waiting_status(self, now):
        if now < self.ack_until:
            self.status, self.message = 'responding', 'Acknowledged; continuing to watch while you respond.'
        elif self.phase == 'quiet' and now < self.quiet_until:
            self.status, self.message = 'cooldown', 'Continuing to watch; reminders are temporarily quiet.'
        elif self.phase == 'followup':
            self.status, self.message = 'followup_pending', 'First cue sent; watching before a possible follow-up.'

    def active(self, now):
        return self.enabled and self.focusing and not self.paused and now >= self.snooze_until

    def fresh_target(self, person, now):
        return (person.valid and person.detected and person.fresh and math.isfinite(person.x) and abs(person.x) <= 1
                and (person.kind != "person" or person.width >= self.config.presence_min_width)
                and 0 <= now-person.timestamp <= self.config.camera_timeout)

    def update(self, person, *, focusing, paused, now, last_motion=-math.inf, blocked=False):
        observed = person.timestamp if person.phone_timestamp is None else person.phone_timestamp
        self.return_requested = False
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
        elif (not math.isfinite(observed) or not 0 <= now-observed <=
              (self.config.camera_timeout if person.phone_timestamp is None else self.config.phone_timeout)):
            status, message = 'unknown', 'Waiting for a fresh phone observation.'
        elif now-last_motion < self.SETTLE_SECONDS or observed < last_motion+self.SETTLE_SECONDS:
            status, message = 'settling', 'Waiting for a clear frame after movement.'
        elif person.phone_visible is None:
            status, message = 'unknown', 'Phone assessment needs one visible upper body and the person detector.'
        elif person.phone_visible and math.isfinite(person.phone_confidence) and person.phone_confidence >= self.config.phone_score:
            status, message = 'possible_phone', 'Possible phone near the person; waiting for sustained detections.'
        elif person.phone_visible is False:
            status, message = 'clear', 'No confident phone detection. This does not establish attention.'
        else:
            status, message = 'unknown', 'Phone candidate is too uncertain to count as present or absent.'
        self.status, self.message = status, message
        if status in ('off', 'standby', 'paused', 'snoozed', 'blocked'):
            self.reset_episode()
            self.ack_until = 0.0
            self.last_frame = observed
            return None
        new_frame = self.last_frame is None or observed > self.last_frame
        if not new_frame:
            if status == 'possible_phone':
                self._waiting_status(now)
            return None
        self.last_frame = observed
        if status != 'possible_phone':
            # Small objects disappear for a frame when hands move or cover them.
            # Keep recent evidence briefly, but never count these frames as hits.
            recent_miss = (status in ('clear', 'unknown') and person.valid
                           and math.isfinite(person.x) and abs(person.x) <= 1
                           and (person.kind != 'person' or person.width >= self.config.presence_min_width)
                           and 0 <= now-person.timestamp <= self.config.camera_timeout
                           and self.last_phone is not None
                           and 0 <= now-self.last_phone <= self.config.phone_miss_grace_seconds)
            if recent_miss:
                self.message += ' Brief detection gap; waiting for another phone sighting.'
            else:
                self.clear_evidence()
            if status == 'clear':
                if self.last_clear is None or observed-self.last_clear > self.config.phone_miss_grace_seconds:
                    self.clear_since = observed
                self.last_clear = observed
                if observed-self.clear_since >= self.config.phone_clear_seconds:
                    had_episode = self.phase != 'watching' or self.episode_approached
                    self.reset_episode()
                    self.return_requested = had_episode
            else:
                # Camera loss, held boxes, low scores and movement are not evidence
                # that the person put the phone away. Keep the episode, not stale hits.
                self.clear_since = self.last_clear = None
            return None
        self.clear_since = self.last_clear = None
        if self.last_phone is None or observed-self.last_phone > self.config.phone_miss_grace_seconds:
            self.first_phone, self.frames = observed, 0
        self.last_phone = observed
        self.frames += 1
        self._waiting_status(now)
        ready = (observed-self.first_phone >= self.config.phone_grace_seconds
                 and self.frames >= self.config.phone_min_frames)
        if not ready or now < self.ack_until:
            return None
        if self.phase == 'followup':
            if now >= self.followup_at:
                return self._remind(now, followup=True)
        elif self.phase != 'quiet' or now >= self.quiet_until:
            return self._remind(now, followup=False)
        return None

    def motion(self, person, reading, *, now, permitted):
        valid_range = (reading.valid and reading.distance_m is not None and math.isfinite(reading.distance_m)
                       and 0 <= now-reading.timestamp <= self.config.sensor_timeout
                       and self.config.near_m <= reading.distance_m <= self.config.max_range_m)
        if not self.active(now) or not permitted or not self.fresh_target(person, now) or person.phone_visible is None or not valid_range or now < self.ack_until:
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
        if approaching and not centered:
            speed = min(0.3,self.config.auto_turn_speed)
            speed *= (1 if person.x > 0 else -1) * (-1 if self.config.turn_invert else 1)
            self.motion_status = 'Facing for follow-up approach'
            return Motion(speed,-speed)
        self.motion_status = 'Parked'
        return STOP

    def snapshot(self, now):
        return {'enabled':self.enabled,'allow_approach':self.allow_approach,'status':self.status,
                'message':self.message,'nudges':self.nudges,'frames':self.frames,
                'observed_seconds':max(0.0,self.last_phone-self.first_phone) if self.first_phone is not None else 0.0,
                'grace_seconds':self.config.phone_grace_seconds,'cooldown_seconds':self.config.phone_cooldown_seconds,
                'phase':self.phase, 'quiet_seconds':max(0.0,self.quiet_until-now),
                'response_seconds':max(0.0,self.ack_until-now),
                'followup_seconds':self.config.phone_followup_seconds,
                'followup_remaining':max(0.0,self.followup_at-now) if self.phase == 'followup' else 0.0,
                'snooze_seconds':max(0.0,self.snooze_until-now),'motion':self.motion_status}
