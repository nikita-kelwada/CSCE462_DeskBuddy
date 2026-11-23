"""Integrated controller. Default mode is mock; hardware requires --hardware."""
import argparse
import logging
import math
import signal
import threading
import time
from collections import deque

from audio import Audio
from attention import AttentionCoach
from autonomy import FacingController
from behaviors import Companion, State
from camera import MockCamera, PersonTracker
from config import load_config
from motors import GPIOZeroDriver, MockMotorDriver, MotorController, Motion, STOP, decide_motion
from safety import SafetyMonitor
from sensors import HardwareSensors, MockSensors, RangeWorker

log = logging.getLogger(__name__)


class Application:
    def __init__(self, config, *, hardware=False, headless=False, mute=False, sound_in_headless=False, live_camera=False):
        config.validate(hardware)
        self.config, self.hardware = config, hardware
        self.live_camera = hardware or live_camera
        self.shutdown_event = threading.Event()
        self.motors = self.sensors = self.ranges = self.camera = self.safety = self.display = self.audio = None
        self.manual = STOP
        self.manual_until = 0.0
        self.follow = False
        self.last_status = -math.inf
        self.attention = AttentionCoach(config)
        self.facing = FacingController(config)
        self.last_safety_reason = None
        self.events = deque(maxlen=60)
        self.event_id = 0
        self.water_enabled = False
        self.water_elapsed = 0.0
        self.water_previous = time.monotonic()
        try:
            self.motors = MotorController(GPIOZeroDriver(config) if hardware else MockMotorDriver(), config)
            self.sensors = HardwareSensors(config) if hardware else MockSensors(config)
            self.ranges = RangeWorker(self.sensors, config)
            self.camera = PersonTracker(config) if self.live_camera else MockCamera(config)
            self.safety = SafetyMonitor(self.motors, self.sensors, self.ranges, self.camera, config)
            self.companion = Companion(config, time.monotonic())
            if not headless:
                from display import Display
                self.display = Display(config)
            self.audio = Audio(not mute and (not headless or sound_in_headless), volume=config.audio_volume)
        except BaseException:
            self.close()
            raise

    def start(self):
        self.ranges.start()
        self.camera.start()
        self.safety.start()

    def notify(self, kind, message):
        self.event_id += 1
        self.events.appendleft({'id': self.event_id, 'kind': kind, 'message': message, 'at': time.time()})

    def drive(self, direction, now, speed=None):
        """Short renewable manual lease, shared by hardware and mock control."""
        self.facing.cancel('Manual control; parked after release')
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
        self.manual, self.manual_until = motions[direction], now + 0.3

    def handle(self, action, now):
        if action in ('quit', 'q'):
            self.shutdown_event.set()
        elif action == 'space':
            self.manual, self.manual_until = STOP, 0
            self.follow = False
            self.facing.cancel('Emergency stop')
            self.safety.trip('Operator emergency stop')
            self.notify('safety', 'Emergency stop. Inspect the robot before resetting.')
        elif action == 'x':
            self.manual, self.manual_until = STOP, 0
            self.safety.reset()
        elif action == 'f':
            self.companion.interact('focus', now)
        elif action == 't':
            self.companion.interact('tap', now)
        elif action in ('1', '2', '3', '4', '5', '6'):
            self.companion.interact(list(State)[int(action)-1].value, now)
        elif action == 'a':
            self.facing.cancel('Following explicitly selected')
            self.follow = not self.follow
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
            elif action == 'i':
                self.sensors.set(failed=not self.sensors.failed)
            elif action == 'v' and not self.live_camera:
                self.camera.set(failed=not self.camera.failed)

    def tick(self, now, *, render_display=True):
        person = self.camera.snapshot()
        reading = self.ranges.snapshot()
        detected = person.detected and person.valid and 0 <= now - person.timestamp <= self.config.camera_timeout
        # Mock snapshot uses its own current clock, which can be microseconds after now.
        if not self.live_camera:
            detected = person.detected and person.valid
            now = time.monotonic()
        if self.safety.reason != self.last_safety_reason:
            if self.safety.reason:
                self.facing.cancel('Safety stop')
                self.manual, self.manual_until = STOP, 0
                self.follow = False
                self.notify('safety', self.safety.reason)
            self.last_safety_reason = self.safety.reason
        if self.sensors.tap():
            if self.companion.state == State.IDLE:
                self.companion.interact('focus', now)
                self.drive('stop', now)
                self.notify('focus', 'Tap started a focus session.')
            elif self.companion.state == State.FOCUS:
                self.attention.snooze_until = now + 300
                self.facing.cancel('Tap acknowledged; check-ins snoozed')
                self.companion.interact('tap', now)
            else:
                self.companion.interact('tap', now)
            self.notify('reaction', 'Tap received. I’m here with you.')
        before = self.companion.state
        self.companion.update(detected, now)
        if before != self.companion.state:
            messages = {State.GREETING: 'Hello! Ready when you are.',
                        State.BREAK: 'Break time. Stretch your shoulders and rest your eyes.',
                        State.CELEBRATION: 'Session complete. Nice work!',
                        State.SLEEPING: 'Resting until you return.'}
            if self.companion.state in messages:
                self.notify('companion', messages[self.companion.state])
            if self.companion.state in (State.GREETING, State.BREAK):
                self.facing.request('arrival' if self.companion.state == State.GREETING else 'break', now)
        nudge = self.attention.update(person, focusing=self.companion.state == State.FOCUS,
                                      paused=self.companion.timer.paused_remaining is not None, now=now)
        if nudge:
            self.companion.react_until = now + 2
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
        active_state = self.companion.state in (State.GREETING, State.IDLE)
        auto_motion = self.facing.update(person, reading, now,
                                        permitted=not self.motors.inhibited and not self.follow and now >= self.manual_until)
        if now < self.manual_until:
            motion = self.manual
            if (not reading.valid or reading.distance_m is None or
                    not 0 <= now - reading.timestamp <= self.config.sensor_timeout or
                    (max(motion.left, motion.right) > 0 and reading.distance_m < self.config.near_m)):
                self.manual, self.manual_until = STOP, 0
                motion = STOP
        elif auto_motion != STOP:
            motion = auto_motion
        elif self.follow and active_state:
            motion = decide_motion(person, reading, self.config, now,
                                   rear_verified=not self.hardware or self.config.rear_verified)
        else:
            motion = STOP
        # The control loop also guards a stalled/dead safety worker.
        last_check = self.safety.last_check
        if last_check is None or now - last_check > self.config.command_timeout:
            self.motors.emergency_stop()
        self.motors.command(motion, now)
        for sound in self.companion.drain_sounds():
            self.audio.play(sound)
        if self.display and render_display:
            self.display.render(self.companion, now, self.safety.reason)
        if now - self.last_status >= 1:
            log.info('state=%s person=%s x=%.2f range=%s motor=%s safety=%s',
                     self.companion.state.value, detected, person.x, reading.distance_m,
                     self.motors.output, self.safety.reason or 'ready')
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
        config.fullscreen = config.fullscreen or args.fullscreen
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
