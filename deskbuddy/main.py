"""Integrated controller. Default mode is mock; hardware requires --hardware."""
import argparse
import logging
import math
import signal
import threading
import time
from collections import deque

from .audio import Audio
from .attention import AttentionCoach
from .phone_coach import PhoneCoach
from .autonomy import FacingController
from .behaviors import Companion, State
from .camera import MockCamera, PersonTracker
from .config import load_config
from .follow import Follower
from .motors import GPIOZeroDriver, MockMotorDriver, MotorController, Motion, STOP
from .safety import SafetyMonitor
from .sensors import HardwareSensors, MockSensors, RangeWorker

log = logging.getLogger(__name__)
presence_log = logging.getLogger('companion.presence')   # data/companion.log on the robot (file only)
presence_log.propagate = False


class Application:
    def __init__(self, config, *, hardware=False, headless=False, mute=False, sound_in_headless=False, live_camera=False):
        config.validate(hardware)
        self.config, self.hardware = config, hardware
        self.live_camera = hardware or live_camera
        self.shutdown_event = threading.Event()
        self.motors = self.sensors = self.ranges = self.camera = self.safety = self.display = self.audio = None
        self.lofi = None
        self.manual = STOP
        self.manual_until = 0.0
        self.follow = config.follow_enabled
        self.last_status = -math.inf
        self.attention = AttentionCoach(config)
        self.phone_coach = PhoneCoach(config)
        self.facing = FacingController(config)
        self.last_safety_reason = None
        self.events = deque(maxlen=60)
        self.event_id = 0
        self.water_enabled = False
        self.water_elapsed = 0.0
        self.water_previous = time.monotonic()
        self.follower = Follower(config)
        self.connect_info = None      # callable -> 'Phone: <address>  code <pairing code>' (web app sets it)
        self.hint_until = 0.0
        self.follow_blocked = False   # set after a search gives up; cleared when someone is seen
        self.came_over = False        # approach needs a return after acknowledgement or break expiry
        self.lifted_since = None      # both edge groups off the table (picked up) since this time
        self.placed_since = None      # back on the table after a real lift, since this time
        self.follower_seen_state = None
        self.follow_choice = None     # None = user never pressed the Follow button; else their choice
        # Phone check-in (focus): the phone coach decides WHEN; the follower does the moving.
        self.phone_checkin = False    # a check-in 'come' mission is running / the robot is near the user
        self.checkin_back_at = None   # when to back away again after reaching the user
        self.checkin_kind = None      # 'phone' (phone coach) or 'attention' (no face in view)
        self.range_far = False        # distance sensor saw nothing close since the last arrival
        self.range_near = 0           # consecutive NEW readings inside presence_range_m
        self.range_stamp = None
        self.started_at = time.monotonic()   # the cat sleeps at startup until a person or a tap wakes it
        self.presence_trace = None
        self.last_moving = -math.inf
        # Cat sounds during lofi: music pauses, a short silence, then the sound, then the music
        # again after another short silence, so the cat never sounds like part of the song.
        self.held_sounds = []         # cat sounds waiting for the silence before them
        self.sounds_at = 0.0          # when the held sounds may play
        self.lofi_resume_at = 0.0     # music stays paused until then (silence after the sound)
        try:
            if not hardware:
                driver = MockMotorDriver()
            elif config.motor_backend == 'l298n_pwm_inputs':
                from .hardware import TrimmedL298NDriver
                driver = TrimmedL298NDriver(config)
            else:
                driver = GPIOZeroDriver(config)
            self.motors = MotorController(driver, config)
            self.sensors = HardwareSensors(config) if hardware else MockSensors(config)
            self.ranges = RangeWorker(self.sensors, config)
            if not self.live_camera:
                self.camera = MockCamera(config)
            elif config.vision_backend in ('yunet', 'person'):
                from .hardware import YuNetTracker
                self.camera = YuNetTracker(config)
            else:
                self.camera = PersonTracker(config)
            self.safety = SafetyMonitor(self.motors, self.sensors, self.ranges, self.camera, config)
            self.companion = Companion(config, time.monotonic())
            if not headless:
                from .display import Display
                self.display = Display(config)
            self.audio = Audio(not mute and (not headless or sound_in_headless), volume=config.audio_volume,
                               backend=config.audio_backend, device=config.audio_device)
            if hardware and not mute and (not headless or sound_in_headless):
                from .lofi import LofiPlayer
                self.lofi = LofiPlayer(config)       # lofi focus music on the robot speaker
            # Brake the instant a cliff sensor fires, not at the next safety poll.
            self.sensors.on_edge = self.safety.on_edge
            if hasattr(self.sensors, 'set_tap_mute'):
                self.sensors.set_tap_mute(self._tap_muted)
        except BaseException:
            self.close()
            raise

    def _tap_muted(self):
        """The speaker and the wheels shake the frame; those must not count as taps."""
        return (self.audio is not None and self.audio.playing()) or time.monotonic() - self.last_moving < 0.6

    def start(self):
        self.ranges.start()
        self.camera.start()
        self.safety.start()

    def notify(self, kind, message):
        self.event_id += 1
        self.events.appendleft({'id': self.event_id, 'kind': kind, 'message': message, 'at': time.time()})

    def drive(self, direction, now, speed=None):
        """Short renewable manual lease, shared by hardware and mock control."""
        self.phone_coach.cancel_motion()
        self.facing.cancel('Manual control; parked after release')
        self.follower.stop('Manual control')     # stops the current move; the Follow SETTING is
        if direction == 'stop':                  # only ever changed by the Follow button
            self.manual, self.manual_until = STOP, 0
            self.motors.stop(now)
            return
        speed = self.config.forward_speed if speed is None else speed
        if isinstance(speed, bool) or not isinstance(speed, (float, int)) or not math.isfinite(speed) or not 0 < speed <= self.config.forward_speed:
            raise ValueError('Speed must be positive and within the configured drive limit')
        motions = {'up': Motion(speed, speed), 'down': Motion(-speed, -speed),
                   'left': Motion(-speed, speed), 'right': Motion(speed, -speed)}
        if direction not in motions:
            raise ValueError('Unknown drive direction')
        if direction == 'down':
            speed = min(speed, self.config.reverse_speed)
            motions[direction] = Motion(-speed, -speed)
        elif direction in ('left', 'right'):
            speed = min(speed, self.config.turn_speed)
            motions[direction] = Motion(-speed, speed) if direction == 'left' else Motion(speed, -speed)
        if self.motors.inhibited:
            raise ValueError('Movement inhibited: inspect sensors and reset the safety latch')
        if self.hardware and direction == 'down' and not self.config.rear_verified:
            raise ValueError('Reverse requires verified rear sensor coverage')
        reading = self.ranges.snapshot()
        if (not reading.valid or reading.distance_m is None or not math.isfinite(reading.distance_m) or
                not self.config.min_range_m <= reading.distance_m <= self.config.max_range_m or
                not 0 <= now - reading.timestamp <= self.config.sensor_timeout):
            raise ValueError('Movement requires fresh range readings')
        if direction != 'down' and reading.distance_m < self.config.near_m:
            raise ValueError('Obstacle too close for forward movement or turns')
        if self.motors.blocked(motions[direction]):
            front = self.motors.front_edge and direction != 'down'
            names = [n.replace('_', ' ') for n, v in (self.safety.previous_edges or {}).items()
                     if v and n.startswith('front' if front else ('rear', 'back'))]
            raise ValueError(f"Blocked by the {'front' if front else 'back'} cliff sensor "
                             f"({', '.join(names) or 'edge'} sees no table). Only moving away from the edge "
                             f"is allowed. If the robot is on the desk, check that sensor's height/angle.")
        self.manual, self.manual_until = motions[direction], now + 0.3

    def handle(self, action, now):
        if action in ('quit', 'q'):
            self.shutdown_event.set()
        elif action == 'space':
            self.manual, self.manual_until = STOP, 0
            self.facing.cancel('Emergency stop')
            self.follower.stop('Emergency stop')
            self.safety.trip('Operator emergency stop', latch=True)
            self.notify('safety', 'Emergency stop. Inspect the robot before resetting.')
        elif action == 'x':
            self.manual, self.manual_until = STOP, 0
            self.safety.reset()
        elif action == 'f':
            self.companion.interact('focus', now)
        elif action == 't':
            self.handle_taps([1], now)
        elif action == 'g':
            self.acknowledge(now)
        elif action in ('1', '2', '3', '4', '5', '6'):
            self.companion.interact(list(State)[int(action)-1].value, now)
        elif action == 'a':
            self.facing.cancel('Following explicitly selected')
            self.follow = not self.follow
            self.follow_choice = self.follow
            self.follow_blocked = False
            self.manual_until = 0
            self.motors.stop(now)
        elif self.display and action in ('m', 'r'):
            if action == 'm':
                self.display.mirror = not self.display.mirror
            else:
                self.display.rotate = not self.display.rotate
        # Manual movement and sensor injection are simulation-only.
        elif not self.hardware:
            s = self.config.forward_speed
            motions = {'up': Motion(s, s), 'down': Motion(-s, -s),
                       'left': Motion(-s, s), 'right': Motion(s, -s)}
            if action in motions:
                self.follower.stop('Manual control')
                self.manual, self.manual_until = motions[action], now + 0.25
            elif action == 'p' and not self.live_camera:
                self.camera.set(detected=not self.camera.snapshot().detected)
            elif action in ('j', 'k', 'l') and not self.live_camera:
                self.camera.set(detected=True, x={'j': -0.7, 'k': 0, 'l': 0.7}[action])
            elif action in ('7', '8', '9'):
                self.sensors.set(distance={'7': 0.3, '8': 0.57, '9': 0.95}[action])
            elif action == 'e':
                edges = self.sensors.read_cliffs()
                front = next((name for name in edges if name.startswith('front')), next(iter(edges)))
                self.sensors.set(edge=not edges[front])
            elif action in ('tap2', 'tap3'):
                self.sensors.set(taps=int(action[-1]))
            elif action == 'i':
                self.sensors.set(failed=not self.sensors.failed)
            elif action == 'v' and not self.live_camera:
                self.camera.set(failed=not self.camera.failed)

    # ------------------------------------------------------------ companion inputs
    def acknowledge(self, now):
        """Tap / web button: stop the break reminder, or snooze focus check-ins."""
        if self.companion.acknowledge(now):
            # 2026-12-01: the robot stays by the user for the whole break; it backs away when the
            # next focus round starts (or the session ends): _update_follower_mission on BREAK -> *
            self.notify('focus', 'Break acknowledged. Enjoy your break!')
            return True
        if self.companion.start_next_round(now):
            return True                      # the FOCUS transition notice says which round
        if self.companion.state == State.FOCUS:
            self.phone_coach.acknowledge(now)
            if self.phone_checkin:
                self._return_from_checkin(now)
            self.attention.snooze_until = now + 300
            self.facing.cancel('Check-in acknowledged')
            self.notify('attention', f'Check-in acknowledged; phone reminders quiet for {self.config.phone_ack_seconds:g} seconds.')
            return True
        return False

    def _return_from_break(self, now):
        """Cancel the approach and give the user space after a tap or break expiry."""
        self.follower_seen_state = self.companion.state
        approached = self.came_over or (self.follower.mission == 'come' and self.follower.approached)
        if self.follower.mission in ('come', 'face', 'wiggle'):
            self.follower.stop('Break acknowledged')
            self.motors.stop(now)
        self.phone_checkin, self.checkin_back_at = False, None
        self.came_over = False
        if self.follow and approached:
            self.follower.start('retreat', now)
            self.notify('robot', 'Backing away to give you space.')

    def current_hint(self, now):
        if self.connect_info is None or now >= self.hint_until:
            return None
        try:
            return self.connect_info()
        except Exception:
            return None

    def handle_taps(self, groups, now):
        for count in groups:
            if count >= 4:
                # 4+ taps: show the phone address and pairing code on the robot screen
                self.hint_until = now + 30
                self.companion.react('notice', now, 1)
                self.notify('reaction', f'{count} taps: showing phone connection info.')
                continue
            if self.companion.focus_pending or (count == 1 and self.companion.alert_active(now)):
                self.acknowledge(now)
                continue
            if count in (2, 3) and self.companion.alert_active(now):
                self.acknowledge(now)
                continue
            if self.companion.state == State.FOCUS and self.phone_checkin and count <= 3:
                self.acknowledge(now)
                continue
            if self.companion.state == State.FOCUS and count == 2:
                self.acknowledge(now)
                self.companion.react('happy', now)
                continue
            message = self.companion.tap(count, now)
            self.notify('reaction', message)

    def _proximity_arrival(self, reading, now):
        """Distance sensor sees something come closer than presence_range_m = someone arrived.
        Only an approach counts (a nearby wall must not keep the cat awake); ignored while moving."""
        distance = None
        if (reading.valid and reading.distance_m is not None and math.isfinite(reading.distance_m)
                and 0 <= now - reading.timestamp <= self.config.sensor_timeout):
            distance = reading.distance_m
        # Ignore the first seconds after startup (sensor settling) and anything while moving.
        if distance is None or now - self.last_moving < 1.0 or now - self.started_at < 5.0:
            self.range_far, self.range_near = False, 0
            return False
        if reading.timestamp == self.range_stamp:      # judge each sensor reading once
            return False
        self.range_stamp = reading.timestamp
        if distance >= self.config.presence_range_m + 0.1:
            self.range_far, self.range_near = True, 0
            return False
        if distance >= self.config.presence_range_m:
            self.range_near = 0
            return False
        # Two readings in a row inside the range after a far one: a single noisy echo (the
        # HC-SR04 often jumps between 'no echo' and a near value) must not count as an arrival.
        self.range_near += 1
        if self.range_far and self.range_near >= 2:
            self.range_far = False
            return True
        return False

    def face_person(self, trigger, now, *, explicit=False):
        """Face person button (explicit) or an auto-facing cue: turn toward the person using the
        follower's tuned turn-in-place pulses. Never interrupts a study-session movement."""
        if self.follower.active and self.follower.mission != 'face':
            return False
        if not self.facing.request(trigger, now, explicit=explicit):
            return False
        self.follower.start('face', now)
        return True

    LIFT_MIN = 0.5       # s with front AND back off the table that counts as picked up (not a bump)
    PLACE_SETTLE = 1.0   # s back on the table before reacting (let it be set down and let go)

    def _check_placed(self, now):
        """Picked up and put down (maybe somewhere else): forget where it was and face the user
        again. A running come/follow drives over from the new spot; otherwise just turn to face."""
        front, back = self.motors.front_edge, self.motors.back_edge
        if front and back:
            self.lifted_since = self.lifted_since or now
            self.placed_since = None
            return
        if self.lifted_since is None:
            return
        if self.placed_since is None:                 # first tick back on the table
            if now - self.lifted_since < self.LIFT_MIN:
                self.lifted_since = None              # a bump or a flicker, not a lift
            else:
                self.placed_since = now
            return
        if front or back:                             # set down at an edge: wait until it's on the table
            self.placed_since = now
            return
        if now - self.placed_since < self.PLACE_SETTLE or self.motors.inhibited:
            return
        self.lifted_since = self.placed_since = None
        self.came_over = False                        # moved away by hand: nothing to back away from
        if self.companion.state == State.SLEEPING:
            return
        log.info('Put back down: facing the user again')
        if self.follower.active and self.follower.mission in ('come', 'follow'):
            self.follower.placed(now)                 # drive over again from the new spot
        elif not self.follower.active:
            self.face_person('put back down', now, explicit=True)

    CHECKIN_STAY = 8.0   # s the robot stays by the user after a phone check-in, then backs away

    def start_checkin(self, kind, now):
        """Focus check-in (phone in hand, or no face in view): drive over with the follower's tuned
        approach; _phone_checkin_moves backs it away again after CHECKIN_STAY or a tap."""
        if self.companion.state != State.FOCUS or self.motors.inhibited:
            return False
        if self.follower.active and self.follower.mission != 'face':
            return False                         # already busy with a move (e.g. backing away)
        self.follower.start('come', now)
        self.phone_checkin, self.checkin_back_at, self.checkin_kind = True, None, kind
        self.came_over = False
        return True

    def _phone_checkin_moves(self, phone_motion, now):
        """Run the phone coach's moves with the follower's tuned turns/approach (the coach's own
        0.3-power moves only hummed on this robot's motors)."""
        if (self.phone_checkin and self.checkin_kind == 'phone' and self.phone_coach.return_requested):
            self._return_from_checkin(now)
        if self.phone_checkin and (self.motors.front_edge or self.companion.state != State.FOCUS
                                   or (self.checkin_kind == 'phone' and not self.phone_coach.active(now))):
            if self.follower.mission == 'come':
                self.follower.stop('Check-in cancelled')   # desk edge, focus over, or reminders off
            self.phone_coach.cancel_motion()
            if (self.came_over and not self.motors.front_edge and self.companion.state == State.FOCUS
                    and self.follower.mission != 'retreat'):
                self.checkin_back_at = now if self.checkin_back_at is None else min(self.checkin_back_at, now)
            elif self.follower.mission != 'retreat':
                self.phone_checkin, self.checkin_back_at = False, None    # edge: just stop there
        if phone_motion.left > 0 and phone_motion.right > 0:          # coach: check-in approach
            self.phone_coach.approach_until = 0.0                    # the follower takes it from here
            self.start_checkin('phone', now)
        elif phone_motion.left * phone_motion.right < 0:              # coach: keep the user in view
            self.phone_coach.turn_until = 0.0
            if now < self.phone_coach.approach_until:
                self.phone_coach.approach_until = 0.0
                self.start_checkin('phone', now)
            elif not self.follower.active:
                self.follower.start('face', now)
        if self.phone_checkin and self.follower.mission is None and self.checkin_back_at is None:
            # check-in move finished: if it drove toward the user, back away after a short stay
            if self.came_over:
                self.checkin_back_at = now + self.CHECKIN_STAY
            else:
                self.phone_checkin = False
        if self.checkin_back_at is not None and now >= self.checkin_back_at:
            self._return_from_checkin(now)

    def _return_from_checkin(self, now):
        approached = self.came_over or (self.follower.mission == 'come' and self.follower.approached)
        if self.follower.mission in ('come', 'face'):
            self.follower.stop('Check-in finished')
            self.motors.stop(now)
        self.phone_coach.cancel_motion()
        self.phone_checkin, self.checkin_back_at, self.came_over = False, None, False
        if approached and not self.motors.front_edge and not self.motors.inhibited:
            self.follower.start('retreat', now)

    def _update_follower_mission(self, before, now, person_seen):
        """Follow = the study-session helper (only while Follow is on):
          break starts       -> come over to the user (they tap once to start the break timer)
          during the break   -> stay by the user
          next focus starts  -> back away to retreat_distance_m, if it came over (out of their space);
          (or session over)     also when the last break ends and the session finishes
          focus              -> otherwise parked, never moving
          celebration        -> a little wiggle
        Outside study sessions it does not drive after the user; Auto facing (optional) only turns."""
        state = self.companion.state
        # Compare with the state THIS logic saw last tick, not the state at the start of the tick:
        # taps (next focus round), website buttons and keys change state before the tick runs.
        before, self.follower_seen_state = self.follower_seen_state, state
        if state != before and state == State.BREAK:
            # A focus check-in must not cancel the new break approach later this tick.
            self.phone_checkin, self.checkin_back_at = False, None
            self.phone_coach.cancel_motion()
        if (state != before and state == State.FOCUS and before != State.BREAK and not self.follow
                and self.follow_choice is not False):
            # Follow is ON by default from the first focus session on, through every later session.
            # Only the user turns it off (button), and then it stays off until they turn it back on.
            self.follow = True
            self.follow_blocked = False
            self.notify('robot', 'Follow person is on for this study session (turn it off anytime).')
        if person_seen:
            self.follow_blocked = False
        if self.follower.mission == 'face' and state != State.SLEEPING and state == before:
            return                                         # Face person / auto facing: let it finish
        if (self.phone_checkin or self.follower.mission == 'retreat') and state == State.FOCUS:
            return                                         # phone check-in / backing away during focus
        if not self.follow or state == State.SLEEPING:
            if self.follower.active:
                self.follower.stop('Parked' if self.follow else 'Following off')
            if not self.follow:
                self.came_over = False
            return
        if state != before:
            if before == State.BREAK and (self.came_over or self.follower.mission == 'come'):
                self._return_from_break(now)
            elif state == State.FOCUS and self.came_over:
                self._return_from_break(now)
            elif state == State.BREAK:
                self.follower.start('come', now)       # come over and remind them to take a break
            elif state == State.CELEBRATION and self.config.celebrate_wiggle:
                if self.follower.near_edge(now) or self.motors.front_edge or self.motors.back_edge:
                    # starting a mission would also cancel an edge back-off half way (2026-11-30 fall)
                    log.info('Celebration wiggle skipped: at a desk edge')
                else:
                    self.follower.start('wiggle', now)
            elif state in (State.IDLE, State.GREETING, State.WAITING) and self.follower.mission == 'follow':
                self.follower.stop('Parked')
        if state == State.FOCUS and self.follower.active and self.follower.mission != 'retreat':
            self.follower.stop('Parked for focus')

    def tick(self, now, *, render_display=True):
        person = self.camera.snapshot()
        reading = self.ranges.snapshot()
        detected = person.detected and person.valid and 0 <= now - person.timestamp <= self.config.camera_timeout
        # Mock snapshot uses its own current clock, which can be microseconds after now.
        if not self.live_camera:
            detected = person.detected and person.valid
            now = time.monotonic()
        # Only someone AT the desk counts: the whole-body detector also sees people far across
        # the room and the odd small false hit, which kept resetting the waiting/sleep clocks.
        far_away = detected and person.kind == 'person' and person.width < self.config.presence_min_width
        if self.safety.reason != self.last_safety_reason:
            if self.safety.reason:
                self.phone_coach.cancel_motion()
                self.phone_coach.clear_evidence()
                self.facing.cancel('Safety stop')
                self.manual, self.manual_until = STOP, 0
                if self.safety.latched or not self.config.auto_rearm:
                    self.follower.stop('Safety stop')   # movement stops; the Follow setting stays
                self.notify('safety', self.safety.reason)
            elif self.last_safety_reason:
                self.notify('safety', 'Safety clear; motors armed.')
            self.last_safety_reason = self.safety.reason
        groups = self.sensors.tap_groups() if hasattr(self.sensors, 'tap_groups') else ([1] if self.sensors.tap() else [])
        if groups:
            self.handle_taps(groups, now)
        arrival = self._proximity_arrival(reading, now)
        if arrival and self.companion.state in (State.SLEEPING, State.WAITING):
            self.notify('companion', 'Distance sensor: someone approached.')
        before = self.companion.state
        was_pending = self.companion.focus_pending
        present = (detected and not far_away) or arrival
        self.companion.update(present, now)
        if self.companion.focus_pending and not was_pending:
            self.notify('focus', f'Break over. Tap the robot once to start focus round '
                                 f'{self.companion.cycle + 1} of {self.companion.cycles}.')
        trace = (self.companion.state.value, present, far_away, arrival)
        if trace != self.presence_trace:
            self.presence_trace = trace
            presence_log.info('state=%-11s present=%-5s camera=%s%s sonar=%s%s', trace[0], present,
                              f'{person.kind or "person"} w={person.width:.2f} x={person.x:+.2f}' if detected else 'nobody',
                              ' (too far, ignored)' if far_away else '',
                              f'{reading.distance_m:.2f}m' if reading.distance_m is not None else '--',
                              ' ARRIVAL' if arrival else '')
        if before != self.companion.state:
            c = self.companion
            messages = {State.GREETING: 'Welcome back!' if c.greeting_kind == 'welcome back' else 'Hello! Person detected.',
                        State.CELEBRATION: 'Focus session complete! Celebrating.',
                        State.BREAK: 'Break time: stand up, stretch and rest your eyes.',
                        State.WAITING: 'You left the desk; waiting for you.',
                        State.SLEEPING: 'Companion sleeping.'}
            if c.state == State.IDLE and before == State.BREAK:
                self.notify('focus', 'Break over. Ready for another session?')
            elif c.state == State.FOCUS and before == State.BREAK:
                self.notify('focus', f'Focus round {c.cycle} of {c.cycles} started. Lock in!')
            elif c.state == State.CELEBRATION and before == State.BREAK:
                self.notify('companion', f'All {c.cycles} focus rounds done! Celebrating.')
            elif c.state in messages:
                self.notify('companion', messages[c.state])
            if not self.follow and c.state in (State.GREETING, State.BREAK):
                self.face_person('arrival' if c.state == State.GREETING else 'break', now)
        self._update_follower_mission(before, now, detected)
        self._check_placed(now)
        phone_nudge = self.phone_coach.update(person, focusing=self.companion.state == State.FOCUS,
                                              paused=self.companion.timer.paused_remaining is not None,
                                              now=now, last_motion=self.last_moving, blocked=self.motors.inhibited or self.motors.front_edge or self.motors.back_edge)
        if phone_nudge:
            self.companion.react('notice', now, 2, message=phone_nudge)
            self.companion.sounds.append('phone_reminder')
            self.notify('attention', phone_nudge)
        nudge = self.attention.update(person, focusing=self.companion.state == State.FOCUS and not self.phone_coach.enabled,
                                      paused=self.companion.timer.paused_remaining is not None, now=now)
        if nudge:
            self.companion.react('notice', now, 2)
            self.companion.sounds.append('notification')
            self.notify('attention', nudge)
            self.face_person('attention check-in', now)   # attention check-in only turns to face the user
        elapsed = max(0, now - self.water_previous)
        self.water_previous = now
        if (self.water_enabled and self.companion.state == State.FOCUS
                and self.companion.timer.paused_remaining is None):
            self.water_elapsed += elapsed
            if self.water_elapsed >= 45 * 60:
                self.water_elapsed %= 45 * 60
                self.companion.sounds.append('notification')
                self.notify('wellbeing', 'Water check: take a sip when you reach a stopping point.')
        free = not self.motors.inhibited and now >= self.manual_until
        phone_motion = self.phone_coach.motion(person, reading, now=now,
                                               permitted=free and not self.motors.front_edge and not self.motors.back_edge)
        self._phone_checkin_moves(phone_motion, now)
        auto_motion = STOP   # facing now runs as the follower's 'face' mission (see face_person)
        follow_motion = self.follower.update(person, reading, now, front_edge=self.motors.front_edge,
                                             back_edge=self.motors.back_edge, permitted=free)
        if self.follower.mission == 'come' and self.follower.approached:
            self.came_over = True        # it drove toward the user this break: back away at next focus
        for kind, message in self.follower.drain_events():
            self.notify('robot', message)
            if kind in ('found', 'reached', 'edge'):
                self.companion.sounds.append(kind)
            if kind == 'reached':
                self.companion.react('happy', now)
                if self.follower.mission is None or self.follower.mission == 'come':
                    self.came_over = True
            if kind in ('lost', 'stuck'):
                self.follow_blocked = True
            if kind == 'faced':
                self.facing.cancel(message)              # shown as the facing status on the website
        if now < self.manual_until:
            motion = self.manual
            if (not reading.valid or reading.distance_m is None or
                    not 0 <= now - reading.timestamp <= self.config.sensor_timeout or
                    (max(motion.left, motion.right) > 0 and reading.distance_m < self.config.near_m)):
                self.manual, self.manual_until = STOP, 0
                motion = STOP
        elif auto_motion != STOP:
            motion = auto_motion
        elif self.follower.active:
            motion = follow_motion
        else:
            motion = STOP
        # The control loop also guards a stalled/dead safety worker.
        last_check = self.safety.last_check
        if last_check is None or now - last_check > self.config.command_timeout:
            self.motors.emergency_stop()
        self.motors.command(motion, now)
        self.companion.phone_check_in = self.phone_checkin and self.follower.mission == 'come'
        self.companion.approaching = ((self.follower.driving or self.companion.phone_check_in) and
                                      self.motors.output.left > 0 and self.motors.output.right > 0)
        if self.motors.output != STOP:
            self.last_moving = now
        if hasattr(self.camera, 'moving'):
            self.camera.moving = self.motors.output != STOP
        if hasattr(self.camera, 'phone_scan'):
            self.camera.phone_scan = (self.phone_coach.active(now) and not self.motors.inhibited
                                      and now-self.last_moving >= self.phone_coach.SETTLE_SECONDS)
        sounds = self.companion.drain_sounds()
        gap = self.config.lofi_sound_gap
        if sounds and self.lofi is not None and gap > 0 and (self.held_sounds or self.lofi.audible):
            # lofi is playing: pause it now and play the cat sound after a moment of silence
            if not self.held_sounds:
                self.sounds_at = now + gap
            self.held_sounds += sounds
            sounds = []
        if self.held_sounds and now >= self.sounds_at:
            sounds, self.held_sounds = self.held_sounds, []
        for sound in sounds:
            self.audio.play(sound)
        if self.lofi is not None:
            # Lofi: only during unpaused focus; silent around every cat sound.
            focusing = (self.companion.state == State.FOCUS and self.companion.timer.paused_remaining is None)
            if self.audio.playing():
                self.lofi_resume_at = now + gap
            quiet = bool(self.held_sounds) or self.audio.playing() or now < self.lofi_resume_at
            self.lofi.update(focusing, quiet=quiet)
        if self.display and render_display:
            self.display.render(self.companion, now, self.safety.reason, hint=self.current_hint(now))
        if now - self.last_status >= 1:
            log.info('state=%s person=%s x=%.2f range=%s motor=%s follow=%s safety=%s',
                     self.companion.state.value, detected, person.x, reading.distance_m,
                     self.motors.output, self.follower.status if self.follow else 'off',
                     self.safety.reason or 'ready')
            if self.phone_coach.active(now) and hasattr(self.camera, 'phone_diagnostics'):
                # Why a phone reminder is / isn't happening: the scan only runs while focus is on,
                # safety is ready (motors not inhibited) and the robot has been still for a moment.
                scan = getattr(self.camera, 'phone_scan', None)
                why = ('' if scan else ' (safety stop: ' + str(self.safety.reason) + ')' if self.motors.inhibited
                       else ' (robot moved)' if scan is False else '')
                d = self.camera.phone_diagnostics()
                log.info('phone: scan=%s%s coach=%s/%s evidence=%s people=%s boxes=%s best=%.2f/%.2f | %s',
                         'on' if scan else 'OFF', why, self.phone_coach.status, self.phone_coach.phase,
                         self.phone_coach.frames, d.get('people'), d.get('phones'), d.get('peak_score') or 0.0,
                         d.get('threshold') or 0.0, d.get('message', ''))
            self.last_status = now

    def run(self, duration=None, demo=False):
        if demo and self.live_camera:
            raise ValueError('--demo requires entirely simulated hardware and camera')
        self.start()
        started = time.monotonic()
        completed = set()
        # Fault -> clear -> wait -> manual reset, then a short complete study cycle.
        # Follow on + a break (key 5): the robot comes over to the simulated person.
        schedule = [(0.7, 'x'), (0.75, 'a'), (0.8, '5'), (0.9, 'j'), (1.2, 'k'),
                    (1.8, '7'), (2.6, 'e'), (3.2, 'e'), (3.9, 'x'),
                    (4.1, '8'), (4.3, 'f'), (5.0, 't')]
        period = 1 / min(self.config.control_hz, self.config.fps)
        while not self.shutdown_event.is_set():
            now = time.monotonic()
            elapsed = now - started
            if duration is not None and elapsed >= duration:
                break
            if self.display:
                for action in self.display.events():
                    self.handle(action, now)
            if demo:
                for index, (at, action) in enumerate(schedule):
                    if elapsed >= at and index not in completed:
                        self.handle(action, now)
                        completed.add(index)
            self.tick(time.monotonic())
            self.shutdown_event.wait(max(0, period - (time.monotonic() - now)))

    def close(self):
        # Attempt every cleanup even if a faulty driver raises during shutdown.
        def cleanup(resource, method='close', default=True):
            if resource is None:
                return default
            try:
                return getattr(resource, method)()
            except Exception:
                log.exception('Cleanup failed for %s.%s', type(resource).__name__, method)
                return False
        cleanup(self.motors, 'emergency_stop')
        cleanup(self.safety)
        range_stopped = cleanup(self.ranges)
        camera_stopped = cleanup(self.camera)
        if camera_stopped is False:
            log.error('Camera driver blocked at shutdown; worker is daemonized')
        if range_stopped:
            cleanup(self.sensors)
        elif range_stopped is False:
            log.error('Range driver blocked; leaving its resources to process teardown')
        cleanup(self.lofi)
        cleanup(self.audio)
        cleanup(self.display)
        cleanup(self.motors)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--config', help='JSON overrides of config.py defaults')
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--hardware', action='store_true')
    mode.add_argument('--mock', action='store_true', help='Default; no GPIO or camera imports')
    parser.add_argument('--headless', action='store_true', help='No Pygame; use --duration for bounded runs')
    parser.add_argument('--mute', action='store_true')
    parser.add_argument('--fullscreen', action='store_true')
    parser.add_argument('--windowed', action='store_true', help='LED screen in a window instead of fullscreen')
    parser.add_argument('--duration', type=float)
    parser.add_argument('--demo', action='store_true', help='Mock scripted scenario; shortened study timers')
    parser.add_argument('--debug', action='store_true')
    parser.add_argument('--live-camera', action='store_true', help='Real vision with simulated motors/sensors')
    parser.add_argument('--autonomy', action='store_true', help='Enable bounded facing at arrival, check-in and break')
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.DEBUG if args.debug else logging.INFO,
                        format='%(asctime)s %(threadName)s %(levelname)s %(name)s: %(message)s')
    app = None
    old_handlers = {}
    try:
        if args.hardware and args.demo:
            raise ValueError('--demo is simulation-only')
        if args.live_camera and args.demo:
            raise ValueError('--demo requires an entirely simulated camera; omit --live-camera')
        if args.duration is not None and (not math.isfinite(args.duration) or args.duration <= 0):
            raise ValueError('--duration must be positive and finite')
        config = load_config(args.config)
        config.autonomy_enabled = config.autonomy_enabled or args.autonomy
        config.fullscreen = (config.fullscreen or args.fullscreen) and not args.windowed
        if args.demo:
            config.focus_seconds, config.break_seconds = 2, 1.5
        app = Application(config, hardware=args.hardware, headless=args.headless, mute=args.mute, live_camera=args.live_camera)
        for sig in (signal.SIGINT, signal.SIGTERM):
            old_handlers[sig] = signal.signal(sig, lambda *_: app.shutdown_event.set())
        app.run(args.duration, args.demo)
        return 0
    except Exception:
        log.exception('Application failed; stopping robot')
        return 1
    finally:
        try:
            if app:
                app.close()
        finally:
            for sig, handler in old_handlers.items():
                signal.signal(sig, handler)


if __name__ == '__main__':
    raise SystemExit(main())
