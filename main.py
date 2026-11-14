"""Integrated controller. Default mode is mock; hardware requires --hardware."""
import argparse
import logging
import math
import signal
import threading
import time

from audio import Audio
from behaviors import Companion, State
from camera import MockCamera, PersonTracker
from config import load_config
from motors import GPIOZeroDriver, MockMotorDriver, MotorController, Motion, STOP, decide_motion
from safety import SafetyMonitor
from sensors import HardwareSensors, MockSensors, RangeWorker

log = logging.getLogger(__name__)


class Application:
    def __init__(self, config, *, hardware=False, headless=False, mute=False):
        config.validate(hardware)
        self.config, self.hardware = config, hardware
        self.shutdown_event = threading.Event()
        self.motors = self.sensors = self.ranges = self.camera = self.safety = self.display = self.audio = None
        self.manual = STOP
        self.manual_until = 0.0
        self.follow = True
        self.last_status = -math.inf
        try:
            self.motors = MotorController(GPIOZeroDriver(config) if hardware else MockMotorDriver(), config)
            self.sensors = HardwareSensors(config) if hardware else MockSensors()
            self.ranges = RangeWorker(self.sensors, config)
            self.camera = PersonTracker(config) if hardware else MockCamera(config)
            self.safety = SafetyMonitor(self.motors, self.sensors, self.ranges, self.camera, config)
            self.companion = Companion(config, time.monotonic())
            if not headless:
                from display import Display
                self.display = Display(config)
            self.audio = Audio(not mute and not headless)
        except BaseException:
            self.close()
            raise

    def start(self):
        self.ranges.start()
        self.camera.start()
        self.safety.start()

    def handle(self, action, now):
        if action in ('quit', 'q'):
            self.shutdown_event.set()
        elif action == 'space':
            self.manual, self.manual_until = STOP, 0
            self.safety.trip('Operator emergency stop')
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
            elif action == 'p':
                self.camera.set(detected=not self.camera.snapshot().detected)
            elif action in ('j', 'k', 'l'):
                self.camera.set(detected=True, x={'j': -0.7, 'k': 0, 'l': 0.7}[action])
            elif action in ('7', '8', '9'):
                self.sensors.set(distance={'7': 0.3, '8': 0.57, '9': 0.95}[action])
            elif action == 'e':
                self.sensors.set(edge=not self.sensors.read_cliffs()['front_left'])
            elif action == 'i':
                self.sensors.set(failed=not self.sensors.failed)
            elif action == 'v':
                self.camera.set(failed=not self.camera.failed)

    def tick(self, now):
        person = self.camera.snapshot()
        reading = self.ranges.snapshot()
        detected = person.detected and person.valid and 0 <= now - person.timestamp <= self.config.camera_timeout
        # Mock snapshot uses its own current clock, which can be microseconds after now.
        if not self.hardware:
            detected = person.detected and person.valid
            now = time.monotonic()
        if self.sensors.tap():
            self.companion.interact('tap', now)
        self.companion.update(detected, now)
        active_state = self.companion.state in (State.GREETING, State.IDLE)
        if now < self.manual_until:
            motion = self.manual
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
        if self.display:
            self.display.render(self.companion, now, self.safety.reason)
        if now - self.last_status >= 1:
            log.info('state=%s person=%s x=%.2f range=%s motor=%s safety=%s',
                     self.companion.state.value, detected, person.x, reading.distance_m,
                     self.motors.output, self.safety.reason or 'ready')
            self.last_status = now

    def run(self, duration=None, demo=False):
        self.start()
        started = time.monotonic()
        completed = set()
        # Fault -> clear -> wait -> manual reset, then a short complete study cycle.
        schedule = [(0.7, 'x'), (1.0, 'k'), (1.8, '7'), (2.6, 'e'),
                    (3.2, 'e'), (3.9, 'x'), (4.1, '8'), (4.3, 'f'), (5.0, 't')]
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
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.DEBUG if args.debug else logging.INFO,
                        format='%(asctime)s %(threadName)s %(levelname)s %(name)s: %(message)s')
    app = None
    old_handlers = {}
    try:
        if args.hardware and args.demo:
            raise ValueError('--demo is simulation-only')
        if args.duration is not None and (not math.isfinite(args.duration) or args.duration <= 0):
            raise ValueError('--duration must be positive and finite')
        config = load_config(args.config)
        config.fullscreen = config.fullscreen or args.fullscreen
        if args.demo:
            config.focus_seconds, config.break_seconds = 2, 1.5
        app = Application(config, hardware=args.hardware, headless=args.headless, mute=args.mute)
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
