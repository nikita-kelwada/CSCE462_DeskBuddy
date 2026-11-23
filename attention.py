"""Face-presence coaching, with a grace period and bounded reminder frequency.

A visible frontal face is a camera signal, not a measure of concentration or gaze.
"""


class AttentionCoach:
    def __init__(self, config):
        self.config = config
        self.enabled = True
        self.snooze_until = 0.0
        self.missing_since = None
        self.last_nudge = None
        self.nudges = 0
        self.status = 'standby'
        self.message = 'Start a focus session to enable camera check-ins.'

    def update(self, person, *, focusing, paused, now):
        fresh = person.valid and 0 <= now - person.timestamp <= self.config.camera_timeout
        if not self.enabled:
            status, message = 'off', 'Attention check-ins are off.'
        elif not focusing:
            status, message = 'standby', 'Check-ins run during focus; breaks are yours.'
        elif paused:
            status, message = 'paused', 'Focus paused. Check-ins are paused too.'
        elif now < self.snooze_until:
            status, message = 'snoozed', 'Check-ins snoozed for five minutes.'
        elif not fresh or person.face_visible is None:
            status, message = 'unknown', 'No reliable face signal. Check the camera.'
        elif person.face_visible:
            status, message = 'visible', 'Face in view. I’ll keep your timer company.'
        else:
            status = 'not_visible' if person.detected else 'away'
            message = 'Face out of view. Reading or looking down can also cause this.' if person.detected else 'You’re out of view. Take your time, then come back.'
        self.status, self.message = status, message
        if status not in ('not_visible', 'away'):
            self.missing_since = None
            return None
        if self.missing_since is None:
            self.missing_since = now
        if (now - self.missing_since >= self.config.attention_grace_seconds and
                (self.last_nudge is None or now - self.last_nudge >= self.config.attention_nudge_seconds)):
            self.last_nudge = now
            self.nudges += 1
            return 'Quick check-in: ready to return to your focus session?'
        return None

    def snapshot(self, now):
        return {'enabled': self.enabled, 'status': self.status, 'message': self.message,
                'missing_seconds': 0 if self.missing_since is None else max(0, now - self.missing_since),
                'snooze_seconds': max(0, self.snooze_until - now), 'nudges': self.nudges,
                'grace_seconds': self.config.attention_grace_seconds,
                'cooldown_seconds': self.config.attention_nudge_seconds,
                'method': 'frontal_face_presence'}
