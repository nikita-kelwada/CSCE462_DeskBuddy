"""Person following, ported from scripts/hardware/diagnostics.py run_follow() as a NON-BLOCKING step.

Call update() every control tick; it returns the Motion to command. Missions:
  'follow'  keep finding/facing/approaching the person (greeting / idle / waiting)
  'come'    break started: drive to the person, stop at follow_target_m (or a big face)
  'wiggle'  celebration dance: a few short turns in place

Start of 'follow' / 'come': look straight ahead first. If nobody is there, peek: turn left, look,
turn right past centre, look, return to centre. Only then the full step-by-step search. Seeing
someone at any point ends the peek right away.

Same behaviour as diagnostics.py: search in small turning steps with still frames in between,
drive forward curving toward the person (the inside wheel slows, never reverses), stop at
the target distance, back off after a front edge and from then on only turn to face them.
Every Motion still goes through MotorController, which enforces the cliff interlock.
"""
from collections import deque
import logging
import math

from .motors import Motion, STOP

log = logging.getLogger(__name__)
trace = logging.getLogger('follow.trace')   # per-frame decisions -> data/follow.log only
trace.propagate = False

# timing / thresholds from diagnostics.py
TURN_PULSE = 0.45        # s per steering nudge when the person is at the image edge
TURN_PULSE_MIN = 0.30    # s per nudge when just off-center. Includes the kick (kick_seconds): on the
                         # 5 V motor supply nudges under ~0.3 s only click the motors, the robot doesn't turn.
SEARCH_PULSE = 0.35      # s per search step (shorter only clicks the motors on the 5 V supply)
SEARCH_SETTLE = 0.6      # s to let autofocus/exposure settle after a search step
FACE_SETTLE = 0.25
SEARCH_LOOKS = 6         # frames checked after each search step before turning again
PEEK_PULSE = 0.40        # s per peek turn at the start (bigger than a search step: a quick look each side)
PEEK_LOOKS = SEARCH_LOOKS  # frames checked at each side of the peek
# (direction, frames to look afterwards): left, back to centre, right, back to centre
PEEK = ((-1, PEEK_LOOKS), (1, 0), (1, PEEK_LOOKS), (-1, 0))
STEER_GAIN = 2.0         # how hard to curve per unit of image offset (x = -1 left edge .. +1 right edge)
STEER_MAX = 0.8          # inside wheel never fully stops (one wheel alone can't pivot this robot)
TURN_SLOWDOWN = 0.5      # forward speed drops by up to this fraction while curving, so the turn wins
STALE_DRIVE = 0.6        # s of driving without a NEW detection (tracker only holding the old box) -> stop
                         # and look: the detector misses blurry frames while moving
LOST_TURN_X = 0.3        # lost them while driving, last seen this far off-centre: turn that way at once
FACE_DEADBAND = 0.25     # while staying, re-face only if further off than this
TURN_IN_PLACE_X = 0.45   # person further off-centre than this: turn in place (both wheels) before driving.
                         # Measured on the robot: one wheel alone can't pivot it (curving left it stuck).
LOST_TIMEOUT = 1.5       # s without detection before searching
LOST_NEAR_M = 0.60       # lost them up close: something this near ahead = it's them
EDGE_BACKOFF = 0.60      # s to reverse after a front edge
EDGE_STUCK_COUNT = 6     # this many front edges within 5 s = stuck
EDGE_FIND_TIMEOUT = 20   # s to look for the person after an edge
FOUND_SOUND_GAP = 10
REAPPROACH_MARGIN_M = 0.35  # follow mode: re-approach when they're this much beyond the target
REAPPROACH_SECONDS = 2.0


class Follower:
    def __init__(self, config):
        self.config = config
        self.mission = None
        self.status = 'parked'
        self.events = []          # (kind, message) for the activity feed / sounds
        self.queue = deque()
        self._reset(0.0)

    def _reset(self, now):
        self.pulse_motion = STOP
        self.pulse_until = self.settle_until = self.fresh_after = now
        self.queue.clear()
        self.last_frame = None
        self.last_seen = -math.inf
        self.last_found_event = -math.inf
        self.driving = False
        self.drive_motion = STOP
        self.approached = False
        self.stay = None            # None / 'reached' / 'edge'
        self.stay_since = now
        self.far_since = None
        self.looks_left = SEARCH_LOOKS
        self.search_dir = 1
        self.search_started = None
        self.edge_times = []
        self.edge_handled = False
        self.peek = []              # start-up wiggle steps still to do
        self.last_x = 0.0           # where the person was last seen in the image
        self.lost_turned = False    # already turned toward where they vanished
        self.last_fresh = -math.inf # last frame with a real detection (not a held box)

    # ------------------------------------------------------------ control
    @property
    def active(self):
        return self.mission is not None

    def start(self, mission, now):
        if mission not in ('follow', 'come', 'wiggle'):
            raise ValueError('Unknown follow mission')
        if self.mission == mission:
            return
        self._reset(now)
        self.mission = mission
        self.status = mission
        if mission in ('follow', 'come'):
            self.peek = list(PEEK)
        if mission == 'wiggle':
            s = self.config.follow_speed
            for motion, seconds in ((Motion(-s, s), .15), (Motion(s, -s), .3), (Motion(-s, s), .3), (Motion(s, -s), .15)):
                self.queue.append((motion, seconds, .05))
        log.info('Follower mission: %s', mission)

    def stop(self, reason='parked'):
        if self.mission is not None:
            log.info('Follower stopped: %s', reason)
        self.mission = None
        self.status = reason
        self.queue.clear()
        self.pulse_until = self.settle_until = 0.0
        self.driving = False

    def _finish(self, kind, message):
        self.events.append((kind, message))
        self.stop(message)

    def drain_events(self):
        events, self.events = self.events, []
        return events

    def _pulse(self, motion, seconds, settle, now):
        self.pulse_motion = motion
        self.pulse_until = now + seconds
        self.settle_until = self.pulse_until + settle
        self.fresh_after = self.settle_until      # judge only frames taken after we stopped
        self.driving = False
        return motion

    def _spin(self, direction):
        """Turn in place: direction +1 = the search direction, -1 = the other way."""
        s = self.config.follow_speed
        turn = Motion(s, -s) if direction > 0 else Motion(-s, s)
        return Motion(-turn.left, -turn.right) if self.config.turn_invert else turn

    def _toward(self, x):
        """Wheel command that turns toward a person at image offset x."""
        s = self.config.follow_speed
        left = Motion(s, -s) if self.config.turn_invert else Motion(-s, s)
        return left if x < 0 else Motion(-left.left, -left.right)

    # ------------------------------------------------------------ step
    def update(self, person, reading, now, *, front_edge=False, back_edge=False, permitted=True):
        mission = self.mission
        motion = self._step(person, reading, now, front_edge=front_edge, back_edge=back_edge, permitted=permitted)
        if mission is not None:
            self._trace(person, reading, now, motion, front_edge, back_edge, mission)
        return motion

    def _trace(self, person, reading, now, motion, front_edge, back_edge, mission):
        """One line per camera frame or change, to logger 'follow' (data/follow.log on the robot)."""
        key = (self.status, motion, person.timestamp)
        if key == getattr(self, '_last_trace', None):
            return
        self._last_trace = key
        seen = (f'x={person.x:+.2f} w={person.width:.2f} {person.kind or "?"}{"" if person.fresh else " held"}'
                if person.detected
                else 'nobody' if person.valid else 'no camera')
        dist = f'{reading.distance_m:.2f}m' if reading.valid and reading.distance_m is not None else '--'
        age = now - person.timestamp if person.valid else float('nan')
        edges = ('F' if front_edge else '-') + ('B' if back_edge else '-')
        trace.info('%-6s %-15s %-24s frame_age=%.2fs dist=%-6s edge=%s stay=%-7s motor=L%+.2f R%+.2f',
                 mission, self.status, seen, age, dist, edges, self.stay or '-', motion.left, motion.right)

    def _step(self, person, reading, now, *, front_edge, back_edge, permitted):
        if self.mission is None:
            return STOP
        if not permitted:
            self.driving = False
            self.pulse_until = min(self.pulse_until, now)
            self.status = 'waiting for safety'
            return STOP
        if now < self.pulse_until:
            return self.pulse_motion
        if self.queue:
            return self._pulse(*self.queue.popleft(), now)
        if now < self.settle_until:
            return STOP
        if self.mission == 'wiggle':
            self.stop('celebrated')
            return STOP
        if front_edge and back_edge:
            self.status = 'lifted'
            self.driving = False
            return STOP

        # Front edge: back off once, then only face the person (never drive forward again).
        if front_edge and not self.edge_handled:
            self.edge_handled = True
            self.edge_times = [t for t in self.edge_times if now - t < 5] + [now]
            if len(self.edge_times) >= EDGE_STUCK_COUNT:
                self._finish('stuck', 'Front edge keeps triggering: check the front cliff sensors.')
                return STOP
            self.events.append(('edge', 'Desk edge ahead: backing off.'))
            self.stay, self.stay_since = 'edge', now
            self.status = 'edge'
            if back_edge:
                return STOP
            s = self.config.follow_speed
            return self._pulse(Motion(-s, -s), EDGE_BACKOFF, FACE_SETTLE, now)
        if not front_edge:
            self.edge_handled = False

        camera_ok = (person.valid and 0 <= now - person.timestamp <= self.config.camera_timeout)
        if not camera_ok:
            self.driving = False
            self.status = 'no camera'
            return STOP
        if person.timestamp < self.fresh_after:
            return STOP                              # still a frame from while we were moving
        if person.timestamp == self.last_frame:      # one decision per camera frame
            return self.drive_motion if self.driving else STOP
        self.last_frame = person.timestamp

        distance = None
        if (reading.valid and reading.distance_m is not None and math.isfinite(reading.distance_m)
                and 0 <= now - reading.timestamp <= self.config.sensor_timeout):
            distance = reading.distance_m
        target = self.config.follow_target_m

        if person.detected:
            return self._seen(person, distance, target, now, front_edge)
        return self._unseen(distance, now)

    def _seen(self, person, distance, target, now, front_edge):
        x = person.x
        if now - self.last_seen > LOST_TIMEOUT and self.stay is None and now - self.last_found_event > FOUND_SOUND_GAP:
            self.events.append(('found', 'Found you!'))
            self.last_found_event = now
        self.last_seen = now
        self.looks_left = SEARCH_LOOKS
        self.search_started = None
        self.peek = []                               # someone's there: no need to peek any more
        self.last_x, self.lost_turned = x, False
        if person.fresh:
            self.last_fresh = now
        self.search_dir = -1 if x < 0 else 1
        if not person.fresh:
            # The tracker is only holding an old box (the detector missed this frame). Never turn
            # on it: the follow log showed repeated turns on a held box spinning right past the
            # person. Keep driving briefly if already rolling, else hold still for a sharp frame.
            if self.driving and now - self.last_fresh <= STALE_DRIVE:
                return self.drive_motion
            self.driving = False
            self.status = 'checking'
            return STOP
        if self.stay:
            self.driving = False
            # follow mode: they walked away -> approach again
            if (self.mission == 'follow' and self.stay == 'reached' and distance is not None
                    and distance > target + REAPPROACH_MARGIN_M and person.width < self._close_frac(person) / 2):
                self.far_since = self.far_since or now
                if now - self.far_since >= REAPPROACH_SECONDS:
                    self.stay, self.far_since, self.approached = None, None, False
                    return STOP
            else:
                self.far_since = None
            if abs(x) > FACE_DEADBAND:
                self.status = 'facing'
                strength = min(1.0, (abs(x) - FACE_DEADBAND) / (1 - FACE_DEADBAND))
                return self._pulse(self._toward(x), TURN_PULSE_MIN + (TURN_PULSE - TURN_PULSE_MIN) * strength,
                                   FACE_SETTLE, now)
            self.status = 'facing you'
            if self.mission == 'come':
                self._finish('reached', 'Facing you from the desk edge.' if self.stay == 'edge' else 'Here I am!')
            return STOP
        close = (distance is not None and distance < target) or (
            person.kind in ('face', 'side', 'person') and person.width > self._close_frac(person))
        if close:
            self.driving = False
            self.stay, self.stay_since = 'reached', now
            self.status = 'reached you'
            if self.mission == 'come':
                self._finish('reached', 'Here I am!')
            else:
                self.events.append(('reached', 'Reached you.'))
            return STOP
        if front_edge:
            self.driving = False
            self.status = 'at edge'
            return STOP
        if abs(x) > TURN_IN_PLACE_X:
            self.status = 'turning to you'
            strength = min(1.0, (abs(x) - FACE_DEADBAND) / (1 - FACE_DEADBAND))
            return self._pulse(self._toward(x), TURN_PULSE_MIN + (TURN_PULSE - TURN_PULSE_MIN) * strength,
                               FACE_SETTLE, now)
        self.drive_motion = self._curve(x)
        self.driving = self.approached = True
        self.status = 'driving'
        return self.drive_motion

    def _close_frac(self, person):
        """Box width (fraction of the frame) that means 'arrived': a whole-body box is much wider than a face."""
        return self.config.person_close_frac if person.kind == 'person' else self.config.face_close_frac

    def _curve(self, x):
        """Drive forward curving toward a person at image offset x: the inside wheel slows a lot,
        and the whole robot slows while turning so it swings round before they leave the frame."""
        sign = -1 if self.config.turn_invert else 1
        steer = max(-STEER_MAX, min(STEER_MAX, x * STEER_GAIN)) * sign
        forward = self.config.follow_speed * (1 - TURN_SLOWDOWN * abs(steer))
        return Motion(min(1.0, forward * (1 + steer)), min(1.0, forward * (1 - steer)))

    def _unseen(self, distance, now):
        was_driving, self.driving = self.driving, False
        if (self.stay is None and self.approached and not self.lost_turned
                and abs(self.last_x) > LOST_TURN_X and (was_driving or now - self.last_seen <= LOST_TIMEOUT)):
            # they slid out of the side of the frame while we drove: turn that way now, don't wait
            self.lost_turned = True
            self.status = 'turning to you'
            return self._pulse(self._toward(self.last_x), TURN_PULSE, SEARCH_SETTLE, now)
        if self.stay is None and self.approached and now - self.last_seen > LOST_TIMEOUT:
            if distance is not None and distance < LOST_NEAR_M:
                # camera lost them but something is right ahead: they're just too close to see
                self.stay, self.stay_since = 'reached', now
                if self.mission == 'come':
                    self._finish('reached', 'Here I am!')
                return STOP
            self.approached = False
            self.looks_left = SEARCH_LOOKS
        if self.stay == 'reached':
            self.status = 'staying'
            if now - self.last_seen > 10:            # really gone: look around again
                self.stay = None
            return STOP
        if self.stay == 'edge':
            if now - self.stay_since > EDGE_FIND_TIMEOUT:
                if self.mission == 'come':
                    self._finish('lost', "Couldn't find you from the desk edge.")
                self.status = 'staying'
                return STOP
        elif now - self.last_seen <= LOST_TIMEOUT:
            self.status = 'lost?'
            return STOP
        if self.looks_left > 0:
            self.looks_left -= 1
            self.status = 'peeking' if self.peek else 'looking'
            return STOP
        if self.peek:
            direction, looks = self.peek.pop(0)
            self.looks_left = looks
            self.status = 'peeking'
            return self._pulse(self._spin(direction), PEEK_PULSE, SEARCH_SETTLE if looks else FACE_SETTLE, now)
        if self.search_started is None:
            self.search_started = now
        if now - self.search_started > self.config.search_timeout:
            self._finish('lost', 'Could not find anyone; parked.')
            return STOP
        self.status = 'searching'
        self.looks_left = SEARCH_LOOKS
        return self._pulse(self._spin(self.search_dir), SEARCH_PULSE, SEARCH_SETTLE, now)

    def snapshot(self):
        return {'mission': self.mission, 'status': self.status}
