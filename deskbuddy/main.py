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
        self.range_far = False        # distance sensor saw nothing close since the last arrival
        self.range_near = 0           # consecutive NEW readings inside presence_range_m
        self.range_stamp = None
        self.started_at = time.monotonic()   # the cat sleeps at startup until a person or a tap wakes it
        self.presence_trace = None
        self.last_moving = -math.inf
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
            # Brake the instant a cliff sensor fires, not at the next safety poll.
            self.sensors.on_edge = self.safety.check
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
        self.follower.stop('Manual control')
        if direction == 'stop':
            self.follow = False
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
        self.follow = False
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
            self.follow = False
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
                self.follow = False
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
        """Double tap / web button: stop the break reminder, or snooze focus check-ins."""
        if self.companion.acknowledge(now):
            self.notify('focus', 'Break reminder acknowledged. Enjoy your break!')
            return True
        if self.companion.state == State.FOCUS:
            self.phone_coach.snooze_until = now + 300
            self.phone_coach.cancel_motion()
            self.phone_coach.clear_evidence()
            self.attention.snooze_until = now + 300
            self.facing.cancel('Check-ins snoozed')
            self.notify('attention', 'Check-ins snoozed for five minutes.')
            return True
        return False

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

    def _update_follower_mission(self, before, now, person_seen):
        """Which autonomous movement fits the companion state (only while Follow is on)."""
        state = self.companion.state
        if person_seen:
            self.follow_blocked = False
        if not self.follow or state in (State.FOCUS, State.SLEEPING):
            if self.follower.active:
                self.follower.stop('Parked' if self.follow else 'Following off')
            return
        if state != before and state == State.CELEBRATION and self.config.celebrate_wiggle:
            self.follower.start('wiggle', now)
        elif state != before and state == State.BREAK:
            self.follower.start('come', now)          # come over and remind them to take a break
        elif state in (State.GREETING, State.IDLE, State.WAITING):
            if self.follower.mission is None and not self.follow_blocked:
                self.follower.start('follow', now)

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
                    self.follow = False
                    self.follower.stop('Safety stop')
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
        present = (detected and not far_away) or arrival
        self.companion.update(present, now)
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
                self.notify('focus', f'Break over: focus round {c.cycle} of {c.cycles}.')
            elif c.state == State.CELEBRATION and before == State.BREAK:
                self.notify('companion', f'All {c.cycles} focus rounds done! Celebrating.')
            elif c.state in messages:
                self.notify('companion', messages[c.state])
            if not self.follow and c.state in (State.GREETING, State.BREAK):
                self.facing.request('arrival' if c.state == State.GREETING else 'break', now)
        self._update_follower_mission(before, now, detected)
        phone_nudge = self.phone_coach.update(person, focusing=self.companion.state == State.FOCUS,
                                              paused=self.companion.timer.paused_remaining is not None,
                                              now=now, last_motion=self.last_moving, blocked=self.motors.inhibited or self.motors.front_edge or self.motors.back_edge)
        if phone_nudge:
            self.companion.react('notice', now, 2)
            self.companion.sounds.append('phone_reminder')
            self.notify('attention', phone_nudge)
        nudge = self.attention.update(person, focusing=self.companion.state == State.FOCUS and not self.phone_coach.enabled,
                                      paused=self.companion.timer.paused_remaining is not None, now=now)
        if nudge:
            self.companion.react('notice', now, 2)
            self.companion.sounds.append('notification')
            self.notify('attention', nudge)
            self.facing.request('attention check-in', now)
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
        auto_motion = self.facing.update(person, reading, now, permitted=free and not self.follower.active and not self.phone_coach.active(now))
        follow_motion = self.follower.update(person, reading, now, front_edge=self.motors.front_edge,
                                             back_edge=self.motors.back_edge, permitted=free)
        for kind, message in self.follower.drain_events():
            self.notify('robot', message)
            if kind in ('found', 'reached', 'edge'):
                self.companion.sounds.append(kind)
            if kind == 'reached':
                self.companion.react('happy', now)
            if kind in ('lost', 'stuck'):
                self.follow_blocked = True
        if now < self.manual_until:
            motion = self.manual
            if (not reading.valid or reading.distance_m is None or
                    not 0 <= now - reading.timestamp <= self.config.sensor_timeout or
                    (max(motion.left, motion.right) > 0 and reading.distance_m < self.config.near_m)):
                self.manual, self.manual_until = STOP, 0
                motion = STOP
        elif phone_motion != STOP:
            motion = phone_motion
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
        self.companion.phone_check_in = phone_motion.left > 0 and phone_motion.right > 0
        self.companion.approaching = ((self.follower.driving or self.companion.phone_check_in) and
                                      self.motors.output.left > 0 and self.motors.output.right > 0)
        if self.motors.output != STOP:
            self.last_moving = now
        if hasattr(self.camera, 'moving'):
            self.camera.moving = self.motors.output != STOP
        for sound in self.companion.drain_sounds():
            self.audio.play(sound)
        if self.display and render_display:
            self.display.render(self.companion, now, self.safety.reason, hint=self.current_hint(now))
        if now - self.last_status >= 1:
            log.info('state=%s person=%s x=%.2f range=%s motor=%s follow=%s safety=%s',
                     self.companion.state.value, detected, person.x, reading.distance_m,
                     self.motors.output, self.follower.status if self.follow else 'off',
                     self.safety.reason or 'ready')
            self.last_status = now

    def run(self, duration=None, demo=False):
        if demo and self.live_camera:
            raise ValueError('--demo requires entirely simulated hardware and camera')
        self.start()
        started = time.monotonic()
        completed = set()
        # Fault -> clear -> wait -> manual reset, then a short complete study cycle.
        schedule = [(0.7, 'x'), (0.8, 'a'), (0.9, 'j'), (1.2, 'k'),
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
