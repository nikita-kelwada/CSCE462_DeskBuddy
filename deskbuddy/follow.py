"""Person following, ported from scripts/hardware/diagnostics.py run_follow() as a NON-BLOCKING step.

Call update() every control tick; it returns the Motion to command. Missions:
  'follow'  keep finding/facing/approaching the person (greeting / idle / waiting)
  'come'    break started: drive to the person, stop at follow_target_m (or a big face)
  'wiggle'  celebration dance: a few short turns in place
  'face'    Face person button / auto facing: turn in place toward the person (fresh sightings
            only, short pulses) until they are centred; give up after FACE_TIMEOUT
  'retreat' next focus round started: back straight away from the user until the distance sensor
            reads retreat_distance_m (twice in a row), a back edge, or retreat_max_seconds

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
TURN_PULSE = 0.30        # s per steering nudge when the person is at the image edge
TURN_PULSE_MIN = 0.15    # s per nudge when just off-center. Includes the kick (kick_seconds).
# Adaptive turn length (the follow log: 79% of turns didn't rotate the robot on the weak 5 V motor
# supply, and fixed long turns overshot when they did). After each turn the next FRESH sighting
# shows what it did: no movement -> next turns longer; swung past the centre -> shorter.
TURN_BOOST_MIN, TURN_BOOST_MAX = 0.6, 1.5   # was 2.5 on the weak Pi 5 V motor supply
TURN_BOOST_UP, TURN_BOOST_DOWN = 1.4, 0.7
TURN_NO_MOVE = 0.06      # |change in x| below this after a turn = the robot didn't rotate
SEARCH_PULSE = 0.20      # s per search step (was 0.35 when the motors ran off the Pi 5 V pin)
SEARCH_SETTLE = 0.6      # s to let autofocus/exposure settle after a search step
FACE_SETTLE = 0.25
SEARCH_LOOKS = 6         # frames checked after each search step before turning again
PEEK_PULSE = 0.25        # s per peek turn at the start (bigger than a search step: a quick look each side)
PEEK_LOOKS = SEARCH_LOOKS  # frames checked at each side of the peek
# (direction, frames to look afterwards): left, back to centre, right, back to centre
PEEK = ((-1, PEEK_LOOKS), (1, 0), (1, PEEK_LOOKS), (-1, 0))
STEER_GAIN = 0.3         # how hard to curve per unit of image offset (x = -1 left edge .. +1 right edge).
                         # 2026-12-01: 0.5 drove an S: the camera is ~0.35 s behind, so a strong correction
                         # keeps going after it already points at the person (x -0.5 -> +0.4 overshoot)
STEER_MAX = 0.25         # inside wheel never fully stops (one wheel alone can't pivot this robot)
STEER_RATE = 1.0        # steering can change by at most this much per second: a slow merge, not a swerve
STEER_DEADBAND = 0.12   # |x| below this counts as centred: drive dead straight (no weaving)
TURN_POWER = 0.75       # turning in place needs more push than driving (0.5 pivots barely rotated)
TURN_SLOWDOWN = 0.3      # forward speed drops by up to this fraction while curving, so the turn wins
DEAD_TURNS_WARN = 4      # this many turns in a row with no movement at all = no motor power
FACE_TIMEOUT = 8.0       # 'face' mission: stop trying after this long (nobody to face)
FACE_CENTRED = 0.15       # 'face' mission: done when the person is this close to the image centre
SONAR_PERSON_M = 1.0      # 'come': camera sees nobody but something is this close straight ahead =
                          # the user (the camera often misses someone sitting close); drive to it
SONAR_STEP = 0.4          # s per forward step in that case
STALE_DRIVE = 0.6        # s of driving without a NEW detection (tracker only holding the old box) -> stop
                         # and look: the detector misses blurry frames while moving
LOST_TURN_X = 0.3        # lost them while driving, last seen this far off-centre: turn that way at once
FACE_DEADBAND = 0.25     # while staying, re-face only if further off than this
TURN_IN_PLACE_DRIVING_X = 0.7   # already rolling: keep curving gently unless they're nearly out of frame
AIM_X = 0.25             # before driving: turn in place until the person is within this of the centre,
                         # then drive straight at them (the diagonal, not an S of curves)
                         # Measured on the robot: one wheel alone can't pivot it (curving left it stuck).
LOST_TIMEOUT = 1.5       # s without detection before searching
LOST_NEAR_M = 0.60       # lost them up close: something this near ahead = it's them
EDGE_BACKOFF = 1.0       # (config edge_backoff_seconds overrides) front edge: reverse until the back sensors see an edge, or this long at most
                         # (no wheel sensor = no real 'stuck' check: the time cap is the backstop)
BACK_EDGE_FORWARD = 0.5  # (config edge_forward_seconds overrides) back edge: move forward off it this long in total
EDGE_SQUEEZE = 1.5       # a back edge this soon after a front edge = squeezed between two: just stop
EDGE_BACKOFF_POWER = 0.7  # power while backing off an edge (config edge_backoff_power; was TURN_POWER 0.75)
EDGE_STUCK_COUNT = 6     # this many front edges within 5 s = stuck
EDGE_MOVE_GUARD = 10     # s after a front edge with no celebration wiggle (it fell off doing one)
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
        self.turn_boost = 1.0     # learned turn-length multiplier: kept across missions (same robot/surface)
        self.dead_turns = 0       # turns in a row that didn't move the image at all
        self.steer, self.steer_at = 0.0, 0.0   # current (eased) steering while driving
        self.turn_from_x = None   # x when the last turn started; judged at the next fresh sighting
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
        self.edge_latched = False  # a front edge was seen while moving forward: back off next
        self.back_handled = False  # this back edge already got its forward move-off
        self.retreat_done = False  # retreat hit a back edge: finish after the move-off
        self.peek = []              # start-up wiggle steps still to do
        self.last_x = 0.0           # where the person was last seen in the image
        self.lost_turned = False    # already turned toward where they vanished
        self.last_fresh = -math.inf # last frame with a real detection (not a held box)

    # ------------------------------------------------------------ control
    @property
    def active(self):
        return self.mission is not None

    def placed(self, now):
        """Picked up and put back down somewhere else: forget the old spot (a desk edge it stopped
        at, or having already arrived) so a running come/follow drives over again from here."""
        self.stay, self.stay_since = None, now
        self.edge_times, self.edge_handled = [], False
        self.edge_latched = False
        self.back_handled = self.retreat_done = False
        self.approached = self.driving = False
        self.drive_motion = STOP
        self.pulse_until = self.settle_until = now
        self.queue.clear()
        self.fresh_after = now
        self.dead_turns = 0
        if self.mission in ('come', 'follow'):
            self.status = self.mission

    def near_edge(self, now):
        """True while backing off a desk edge, parked at one, or within EDGE_MOVE_GUARD s of one.
        A spin there (celebration wiggle) swings the corners past the cliff sensors and off the desk."""
        return (self.status == 'edge' or self.stay == 'edge'
                or bool(self.edge_times and now - self.edge_times[-1] < EDGE_MOVE_GUARD))

    def start(self, mission, now):
        if mission not in ('follow', 'come', 'wiggle', 'retreat', 'face'):
            raise ValueError('Unknown follow mission')
        if self.mission == mission:
            return
        self._reset(now)
        self.mission = mission
        self.status = mission
        if mission in ('follow', 'come'):
            self.peek = list(PEEK)
        self.retreat_started, self.retreat_stamp, self.retreat_far = now, None, 0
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
        s = max(self.config.follow_speed, TURN_POWER)
        turn = Motion(s, -s) if direction > 0 else Motion(-s, s)
        return Motion(-turn.left, -turn.right) if self.config.turn_invert else turn

    def _turn(self, x, base, settle, now):
        """Turn in place toward image offset x for `base` seconds scaled by the learned boost."""
        self.turn_from_x = x
        return self._pulse(self._toward(x), base * self.turn_boost, settle, now)

    def _learn_turn(self, x):
        """Fresh sighting after a turn: adapt the turn length to what that turn actually did."""
        before, self.turn_from_x = self.turn_from_x, None
        if before is None:
            return
        if before * x < 0 and abs(x) > FACE_CENTRED:                  # swung past the centre
            self.turn_boost = max(TURN_BOOST_MIN, self.turn_boost * TURN_BOOST_DOWN)
        elif abs(x - before) < TURN_NO_MOVE:                           # didn't rotate (stalled)
            self.turn_boost = min(TURN_BOOST_MAX, self.turn_boost * TURN_BOOST_UP)
            self.dead_turns += 1
            if self.dead_turns == DEAD_TURNS_WARN:
                # 2026-11-30: the power bank on the motor driver switched itself off and the robot
                # sat there 'turning' for minutes with the person frozen in the image
                self.events.append(('no_power', 'The wheels are not moving the robot: check motor power '
                                                '(is the power bank on?) and the wheels.'))
            log.info('turn %+.2f -> %+.2f: next turns x%.2f', before, x, self.turn_boost)
            return
        self.dead_turns = 0
        log.info('turn %+.2f -> %+.2f: next turns x%.2f', before, x, self.turn_boost)

    def _back_off(self, now):
        """Front edge: back straight off it once, then only face the person (never drive forward again)."""
        self.edge_latched = False
        self.edge_handled = True
        self.driving = False
        self.queue.clear()
        self.edge_times = [t for t in self.edge_times if now - t < 5] + [now]
        if len(self.edge_times) >= EDGE_STUCK_COUNT:
            self._finish('stuck', 'Front edge keeps triggering: check the front cliff sensors.')
            return STOP
        self.events.append(('edge', 'Desk edge ahead: backing off.'))
        self.stay, self.stay_since = 'edge', now
        self.status = 'edge'
        s = self.config.edge_backoff_power
        return self._pulse(Motion(-s, -s), self.config.edge_backoff_seconds or EDGE_BACKOFF, FACE_SETTLE, now)

    def _forward_off(self, now):
        """Back edge while reversing: the mirror of _back_off. The motor reflex already jumped forward
        (edge_reflex_*); keep moving forward off the edge for BACK_EDGE_FORWARD s in total."""
        self.back_handled = True
        self.driving = False
        self.queue.clear()
        if self.mission == 'retreat':
            self.retreat_done = True             # then stop backing away
        self.events.append(('edge', 'Desk edge behind: moving forward.'))
        self.status = 'edge behind'
        s = self.config.edge_backoff_power
        return self._pulse(Motion(s, s), self.config.edge_forward_seconds or BACK_EDGE_FORWARD, FACE_SETTLE, now)

    def _toward(self, x):
        """Wheel command that turns toward a person at image offset x."""
        s = max(self.config.follow_speed, TURN_POWER)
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
        if self.mission == 'wiggle' and (front_edge or back_edge):
            self.stop('Edge during celebration: stopped')   # its queued spins skip the edge checks below
            return STOP
        # Recheck safety on EVERY control tick, including during pulses and
        # between camera frames. A new range sample must stop an old drive command.
        current = self.pulse_motion if now < self.pulse_until else self.drive_motion if self.driving else STOP
        if not back_edge:
            self.back_handled = False
        just_left_front = bool(self.edge_times) and now - self.edge_times[-1] < EDGE_SQUEEZE
        if (back_edge and not front_edge and not self.back_handled and not just_left_front
                and (current.left < 0 or current.right < 0)):
            # Same as a front edge, mirrored (2026-12-01): move forward off it on this very tick.
            # Not while backing off a front edge: squeezed between two edges it just stops.
            return self._forward_off(now)
        blocked = ((front_edge and (current.left > 0 or current.right > 0)) or
                   (back_edge and (current.left < 0 or current.right < 0)))
        if blocked or (front_edge and back_edge):
            self.driving = False
            self.pulse_until = self.settle_until = now
            self.queue.clear()
            self.status = 'at edge'
            if front_edge and not back_edge and not self.edge_handled:
                # Reverse on this very tick (it used to wait one tick, ~0.1 s, and tipped over the lip).
                # The back-off also covers a one-reading flicker at the edge (2026-12-01).
                return self._back_off(now)
            return STOP
        if current != STOP:
            camera_ok = person.valid and 0 <= now - person.timestamp <= self.config.camera_timeout
            range_ok = (reading.valid and reading.distance_m is not None and math.isfinite(reading.distance_m)
                        and self.config.min_range_m <= reading.distance_m <= self.config.max_range_m
                        and 0 <= now - reading.timestamp <= self.config.sensor_timeout)
            if not camera_ok or not range_ok:
                self.driving = False
                self.pulse_until = self.settle_until = now
                self.queue.clear()
                self.status = 'waiting for safety'
                return STOP
            if current.left > 0 and current.right > 0 and reading.distance_m <= self.config.follow_target_m:
                self.driving = False
                self.pulse_until = self.settle_until = now
                if self.mission == 'retreat':
                    return STOP                  # moving off a back edge: never run into the user
                self.stay, self.stay_since = 'reached', now
                self.status = 'reached you'
                if self.mission == 'come':
                    self._finish('reached', 'Here I am!')
                else:
                    self.events.append(('reached', 'Reached you.'))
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
        if self.mission == 'retreat':
            return self._retreat(reading, now, back_edge)
        if self.mission == 'face' and now - self.retreat_started >= FACE_TIMEOUT:
            self._finish('faced', 'Could not see anyone to face; parked.')
            return STOP
        if front_edge and back_edge:
            self.status = 'lifted'
            self.driving = False
            return STOP

        # Front edge (now, or latched from a brief reading): back off once, then only face the person.
        if (front_edge or self.edge_latched) and not self.edge_handled:
            if back_edge:
                self.edge_latched, self.edge_handled = False, True
                self.stay, self.stay_since, self.status = 'edge', now, 'edge'
                return STOP
            return self._back_off(now)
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

        if self.mission == 'face':
            return self._face(person, now)
        if person.detected:
            return self._seen(person, distance, target, now, front_edge)
        return self._unseen(distance, now)

    def _face(self, person, now):
        """Turn in place toward the person; never drives. Turns only on fresh sightings."""
        if now - self.retreat_started >= FACE_TIMEOUT:      # retreat_started = mission start time
            self._finish('faced', 'Could not see anyone to face; parked.')
            return STOP
        if not person.detected or not person.fresh:
            self.status = 'looking for you'
            return STOP
        self._learn_turn(person.x)
        if abs(person.x) <= FACE_CENTRED:
            self._finish('faced', 'Facing you.')
            return STOP
        self.status = 'facing'
        strength = min(1.0, abs(person.x) / (1 - FACE_CENTRED))
        return self._turn(person.x, TURN_PULSE_MIN + (TURN_PULSE - TURN_PULSE_MIN) * strength,
                           FACE_SETTLE, now)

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
        if person.fresh:
            self._learn_turn(x)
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
                return self._turn(x, TURN_PULSE_MIN + (TURN_PULSE - TURN_PULSE_MIN) * strength,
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
        if abs(x) > (TURN_IN_PLACE_DRIVING_X if self.driving else AIM_X):
            self.status = 'turning to you'
            strength = min(1.0, (abs(x) - FACE_DEADBAND) / (1 - FACE_DEADBAND))
            return self._turn(x, TURN_PULSE_MIN + (TURN_PULSE - TURN_PULSE_MIN) * strength,
                               FACE_SETTLE, now)
        if not self.driving:
            self.steer, self.steer_at = 0.0, now     # start straight, then ease into the curve
        self.drive_motion = self._curve(x, now)
        self.driving = self.approached = True
        self.status = 'driving'
        return self.drive_motion

    def _retreat(self, reading, now, back_edge):
        """Back straight away from the user (the sonar faces them) so the robot isn't in their space."""
        if back_edge or self.retreat_done:
            self._finish('retreated', 'Backed away as far as the desk edge allows.')
            return STOP
        if now - self.retreat_started >= self.config.retreat_max_seconds:
            self._finish('retreated', 'Backed away: out of your space.')
            return STOP
        distance = reading.distance_m if reading.valid else None
        if distance is not None and math.isfinite(distance) and reading.timestamp != self.retreat_stamp:
            self.retreat_stamp = reading.timestamp
            # Two NEW readings in a row: one noisy echo (often 'no echo' = max range) can't end it early.
            self.retreat_far = self.retreat_far + 1 if distance >= self.config.retreat_distance_m else 0
            if self.retreat_far >= 2:
                self._finish('retreated', f'Backed away to {distance:.2f} m: out of your space.')
                return STOP
        self.status = 'backing away'
        self.driving = True
        s = self.config.follow_speed
        self.drive_motion = Motion(-s, -s)
        return self.drive_motion

    def _close_frac(self, person):
        """Box width (fraction of the frame) that means 'arrived': a whole-body box is much wider than a face."""
        return self.config.person_close_frac if person.kind == 'person' else self.config.face_close_frac

    def _curve(self, x, now=None):
        """Drive forward curving toward a person at image offset x. The steering eases toward its
        target at STEER_RATE per second (like merging into a lane), so one camera frame can't swerve it."""
        sign = -1 if self.config.turn_invert else 1
        aim = 0.0 if abs(x) < STEER_DEADBAND else x
        target = max(-STEER_MAX, min(STEER_MAX, aim * STEER_GAIN)) * sign
        if now is None:
            steer = target
        else:
            dt = max(0.0, min(0.5, now - self.steer_at))
            step = STEER_RATE * dt
            steer = self.steer + max(-step, min(step, target - self.steer))
            self.steer, self.steer_at = steer, now
        forward = self.config.follow_speed * (1 - TURN_SLOWDOWN * abs(steer))
        return Motion(min(1.0, forward * (1 + steer)), min(1.0, forward * (1 - steer)))

    def _unseen(self, distance, now):
        was_driving, self.driving = self.driving, False
        if (self.mission == 'come' and self.stay is None and distance is not None
                and distance < SONAR_PERSON_M):
            # Camera misses the user but the distance sensor sees them straight ahead: go to them.
            target = self.config.follow_target_m
            if distance <= target + 0.05:
                self.stay, self.stay_since = 'reached', now
                self._finish('reached', 'Here I am!')
                return STOP
            self.approached = True
            self.status = 'approaching (distance sensor)'
            s = self.config.follow_speed
            return self._pulse(Motion(s, s), SONAR_STEP, FACE_SETTLE, now)
        if (self.stay is None and self.approached and not self.lost_turned
                and abs(self.last_x) > LOST_TURN_X and (was_driving or now - self.last_seen <= LOST_TIMEOUT)):
            # they slid out of the side of the frame while we drove: turn that way now, don't wait
            self.lost_turned = True
            self.status = 'turning to you'
            return self._turn(self.last_x, TURN_PULSE, SEARCH_SETTLE, now)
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
