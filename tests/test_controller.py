import math
from pathlib import Path
import subprocess
import sys
import threading
import time
import unittest
from unittest.mock import patch

from deskbuddy.behaviors import Companion, State
from deskbuddy.camera import Person
from deskbuddy.config import Config, load_config
from deskbuddy.main import Application
from deskbuddy.motors import MockMotorDriver, MotorController, Motion, STOP, decide_motion
from deskbuddy.safety import SafetyMonitor
from deskbuddy.sensors import MockSensors, RangeWorker, SensorReading
from deskbuddy.timer import Countdown


class Box:
    def __init__(self, value):
        self.value = value

    def snapshot(self):
        return self.value


class PlannerTests(unittest.TestCase):
    def setUp(self):
        self.c = Config()
        self.person = Person(True, 0, 10, True)
        self.reading = SensorReading(0.9, 10, True)

    def plan(self, person=None, reading=None, rear=False):
        return decide_motion(person or self.person, reading or self.reading, self.c, 10, rear)

    def test_approach_and_stop_band(self):
        self.assertEqual(self.plan(), Motion(0.25, 0.25))
        for distance in (self.c.near_m, 0.57, self.c.far_m):
            self.assertEqual(self.plan(reading=SensorReading(distance, 10, True)), STOP)

    def test_turn_direction_and_deadband(self):
        self.assertEqual(self.plan(Person(True, -0.5, 10, True)), Motion(-0.2, 0.2))
        self.assertEqual(self.plan(Person(True, 0.5, 10, True)), Motion(0.2, -0.2))
        self.assertEqual(self.plan(Person(True, 0.1, 10, True)), Motion(0.25, 0.25))

    def test_reverse_requires_rear_verification(self):
        reading = SensorReading(0.3, 10, True)
        self.assertEqual(self.plan(reading=reading), STOP)
        self.assertEqual(self.plan(reading=reading, rear=True), Motion(-0.18, -0.18))

    def test_person_loss_faults_staleness(self):
        for p in (Person(False, 0, 10, True), Person(True, 0, 10, False),
                  Person(True, 0, 8, True), Person(True, math.nan, 10, True),
                  Person(True, 0, 11, True)):
            with self.subTest(p=p):
                self.assertEqual(self.plan(person=p), STOP)

    def test_range_faults(self):
        for value in (None, math.nan, math.inf, -1, 99):
            self.assertEqual(self.plan(reading=SensorReading(value, 10, True)), STOP)
        self.assertEqual(self.plan(reading=SensorReading(0.9, 8, True)), STOP)
        self.assertEqual(self.plan(reading=SensorReading(0.9, 10, False)), STOP)


class MotorTests(unittest.TestCase):
    def setUp(self):
        self.c = Config()
        self.driver = MockMotorDriver()
        self.motor = MotorController(self.driver, self.c, now=0)

    def test_startup_inhibited_and_ramp(self):
        self.motor.forward(1, 0.1)
        self.assertEqual(self.driver.output, STOP)
        self.motor.arm(0.1)
        self.motor.forward(1, 0.2)
        self.assertAlmostEqual(self.driver.output.left, 0.06)
        self.motor.forward(1, 0.3)
        self.assertAlmostEqual(self.driver.output.left, 0.12)
        self.motor.emergency_stop()
        self.assertEqual(self.driver.output, STOP)
        self.motor.forward(1, 0.4)
        self.assertEqual(self.driver.output, STOP)

    def test_normal_stop_is_immediate(self):
        self.motor.arm(0)
        self.motor.forward(1, 0.1)
        self.motor.stop(0.11)
        self.assertEqual(self.driver.output, STOP)

    def test_watchdog_and_invalid_command(self):
        self.motor.arm(0)
        self.motor.forward(0.4, 0.1)
        self.assertFalse(self.motor.watchdog(0.4))
        self.assertEqual(self.driver.output, STOP)
        for motion in (Motion(math.nan, 0), Motion(2, 0)):
            with self.assertRaises(ValueError):
                self.motor.command(motion, 0.5)

    def test_direction_changes_pass_through_zero(self):
        self.motor.arm(0)
        self.motor.forward(0.3, 0.1)
        self.motor.backward(0.3, 0.2)
        self.assertAlmostEqual(self.driver.output.left, 0)
        self.motor.backward(0.3, 0.3)
        self.assertLess(self.driver.output.left, 0)


class SafetyTests(unittest.TestCase):
    def setUp(self):
        self.c = Config(safe_settle=0.1)
        self.driver = MockMotorDriver()
        self.motor = MotorController(self.driver, self.c, now=10)
        self.source = MockSensors()
        self.ranges = Box(SensorReading(0.9, 10, True))
        self.camera = Box(Person(True, 0, 10, True))
        self.safety = SafetyMonitor(self.motor, self.source, self.ranges, self.camera, self.c)

    def arm(self):
        self.assertTrue(self.safety.check(10))
        self.assertTrue(self.safety.reset(10.11))
        self.motor.forward(0.2, 10.2)
        self.assertGreater(self.driver.output.left, 0)

    def test_either_shared_line_stops_and_latches_motion(self):
        self.c.cliff_pins = {'front_pair':26, 'rear_pair':21}
        self.source.edges = {'front_pair':False, 'rear_pair':False}
        for group in self.source.edges:
            with self.subTest(group=group):
                self.safety.last_check = self.safety.healthy_since = None
                self.motor.emergency_stop()
                self.arm()
                self.source.edges[group] = True
                self.assertFalse(self.safety.check(10.21))
                self.assertEqual(self.driver.output, STOP)
                self.source.edges[group] = False
                self.assertTrue(self.safety.check(10.22))
                self.assertTrue(self.motor.inhibited, 'clearing a group must not automatically resume')

    def test_edge_stops_and_latches_all_directions(self):
        self.arm()
        self.source.set(edge=True)
        self.assertFalse(self.safety.check(10.21))
        self.assertEqual(self.driver.output, STOP)
        for cmd in (Motion(0.2, 0.2), Motion(-0.2, -0.2), Motion(-0.2, 0.2)):
            self.motor.command(cmd, 10.22)
            self.assertEqual(self.driver.output, STOP)
        self.assertFalse(self.safety.reset(10.23))
        self.source.set(edge=False)
        self.assertTrue(self.safety.check(10.23))
        self.assertFalse(self.safety.reset(10.25))
        self.assertTrue(self.motor.inhibited)
        self.assertTrue(self.safety.reset(10.34))
        self.assertFalse(self.motor.inhibited)

    def test_gpio_callback_brakes_without_camera_or_range_access(self):
        self.arm()
        self.source.set(edge=True)
        with patch.object(self.ranges, 'snapshot', side_effect=AssertionError('range lock')), \
                patch.object(self.camera, 'snapshot', side_effect=AssertionError('camera lock')):
            self.safety.on_edge()
        self.assertEqual(self.driver.output, STOP)
        self.assertTrue(self.safety.latched)

    def test_poll_brakes_before_accessing_other_sensors(self):
        self.arm()
        self.source.set(edge=True)
        with patch.object(self.source, 'read_ir', side_effect=AssertionError('slow IR')):
            self.assertFalse(self.safety.check(10.21))
        self.assertEqual(self.driver.output, STOP)
        self.assertIn('Desk edge', self.safety.reason)

    def test_cliff_fault_does_not_auto_rearm_when_signal_clears(self):
        self.c.auto_rearm = True
        self.arm()
        self.source.set(edge=True)
        self.safety.on_edge()
        self.source.set(edge=False)
        self.safety.last_check = None
        self.safety.check(10.21)
        self.ranges.value = SensorReading(.9, 11, True)
        self.camera.value = Person(True, 0, 11, True)
        self.safety.last_check = None
        self.safety.check(11)
        self.assertTrue(self.motor.inhibited)

    def test_invalid_cliff_range_camera(self):
        for kind in ('cliff', 'range', 'camera'):
            with self.subTest(kind=kind):
                self.setUp()
                self.arm()
                if kind == 'cliff':
                    self.source.set(failed=True)
                elif kind == 'range':
                    self.ranges.value = SensorReading(math.nan, 10.2, False)
                else:
                    self.camera.value = Person()
                self.assertFalse(self.safety.check(10.21))
                self.assertEqual(self.driver.output, STOP)

    def test_stale_range_and_watchdog(self):
        self.arm()
        self.ranges.value = SensorReading(0.9, 9, True)
        self.assertFalse(self.safety.check(10.21))
        self.assertEqual(self.driver.output, STOP)
        self.setUp()
        self.arm()
        self.ranges.value = SensorReading(0.9, 10.46, True)
        self.assertFalse(self.safety.check(10.46))
        self.assertTrue(self.motor.inhibited)

    def test_gpio_exception_stops(self):
        self.arm()
        with patch.object(self.source, 'read_cliffs', side_effect=OSError('disconnected')):
            self.assertFalse(self.safety.check(10.21))
        self.assertEqual(self.driver.output, STOP)


class BehaviorTests(unittest.TestCase):
    def setUp(self):
        self.c = Config(focus_seconds=2, break_seconds=1, sleep_seconds=4)
        self.pet = Companion(self.c, 0)

    def test_greeting_idle_sleep(self):
        self.pet.update(True, 0)
        self.assertEqual(self.pet.state, State.GREETING)
        self.assertEqual(self.pet.drain_sounds(), ['greeting'])
        self.pet.update(True, 2)
        self.assertEqual(self.pet.state, State.IDLE)
        self.pet.update(False, 6.1)
        self.assertEqual(self.pet.state, State.SLEEPING)
        self.pet.update(True, 7)
        self.assertEqual(self.pet.state, State.GREETING)

    def test_complete_focus_cycle_without_person(self):
        self.pet.interact('focus', 0)
        self.pet.update(False, 1.99)
        self.assertEqual(self.pet.state, State.FOCUS)
        self.pet.update(False, 2)
        # Session completion: celebrate first, then the break reminder.
        self.assertEqual(self.pet.state, State.CELEBRATION)
        self.assertEqual(self.pet.sessions, 1)
        self.pet.update(False, 2 + self.pet.config.celebration_seconds)
        self.assertEqual(self.pet.state, State.BREAK)
        self.assertTrue(self.pet.alert_active(self.pet.entered))
        self.assertTrue(self.pet.acknowledge(self.pet.entered))      # the break starts on a tap
        end = self.pet.entered + self.pet.config.break_seconds
        self.pet.update(False, end)
        self.assertEqual(self.pet.state, State.IDLE)
        sounds = self.pet.drain_sounds()
        self.assertEqual(sounds[0], 'greeting')                    # focus start (upbeat cue since a39e063)
        self.assertIn('celebration', sounds)
        self.assertIn('break_alert', sounds)
        self.assertEqual(sounds[-1], 'break_over')

    def test_tap_wakes_and_reacts_without_interrupting_focus(self):
        self.pet.interact('tap', 0)
        self.assertEqual(self.pet.state, State.GREETING)
        self.pet.interact('focus', 1)
        self.pet.interact('tap', 2)
        self.assertEqual(self.pet.state, State.FOCUS)
        self.assertGreater(self.pet.react_until, 2)
        self.assertEqual(self.pet.timer.deadline, 3)

    def test_timer_cancel(self):
        timer = Countdown()
        self.assertFalse(timer.expired(100))
        timer.start(2, 10)
        self.assertEqual(timer.remaining(11), 1)
        self.assertTrue(timer.expired(12))
        timer.cancel()
        self.assertFalse(timer.expired(100))


class IntegrationTests(unittest.TestCase):
    def test_scripted_demo_moves_then_edge_stops_outputs(self):
        app = Application(Config(), headless=True)
        trace = []
        original_tick = app.tick

        def record_tick(now):
            original_tick(now)
            trace.append((app.motors.output, app.safety.reason, app.follower.drive_motion))

        try:
            with patch.object(app, 'tick', side_effect=record_tick):
                app.run(duration=2.95, demo=True)
            outputs = [motion for motion, _, _ in trace]
            self.assertTrue(any(m.left > 0 and m.right > 0 for m in outputs), 'demo must approach')
            # Follower (hardware diagnostic behaviour): curve toward a person on the left, inside wheel slowed.
            # The follower curves (no spin-in-place) toward the person on the left; the default
            # 0.6/s motor ramp is too slow for that short demo segment to show in the output itself.
            commands = [command for _, _, command in trace]
            self.assertTrue(any(0 <= m.left < m.right for m in commands), 'demo must curve left')
            edge_outputs = [motion for motion, reason, _ in trace if 'Desk edge' in reason]
            self.assertTrue(edge_outputs, 'demo must exercise the edge fault')
            self.assertTrue(all(m == STOP for m in edge_outputs))
            self.assertTrue(app.motors.inhibited)
        finally:
            app.close()
        self.assertEqual(app.motors.driver.output, STOP)

    def test_safety_runs_while_controller_is_stalled(self):
        app = Application(Config(safe_settle=0.03), headless=True)
        try:
            app.start()
            time.sleep(0.08)
            self.assertTrue(app.safety.reset())
            app.motors.forward(0.25, time.monotonic() + 0.05)
            self.assertGreater(app.motors.output.left, 0)
            app.sensors.set(edge=True)
            deadline = time.monotonic() + 0.2
            while not app.motors.inhibited and time.monotonic() < deadline:
                time.sleep(0.005)
            self.assertTrue(app.motors.inhibited)
            self.assertEqual(app.motors.output, STOP)
        finally:
            app.close()

    def test_command_watchdog_stops_stalled_main(self):
        c = Config(safe_settle=0.02, command_timeout=0.08)
        app = Application(c, headless=True)
        try:
            app.start()
            time.sleep(0.06)
            self.assertTrue(app.safety.reset())
            app.motors.forward(0.25, time.monotonic())
            deadline = time.monotonic() + 0.3
            while not app.motors.inhibited and time.monotonic() < deadline:
                time.sleep(0.005)
            self.assertTrue(app.motors.inhibited)
            self.assertEqual(app.motors.output, STOP)
            # Wait for the monitor's complete check: watchdog inhibits outputs
            # before check() records the corresponding fault reason.
            with app.safety.lock:
                self.assertEqual(app.safety.reason, 'Control command timeout')
        finally:
            app.close()

    def test_control_stops_if_safety_heartbeat_stalls(self):
        app = Application(Config(), headless=True)
        try:
            now = time.monotonic()
            app.motors.arm(now)
            app.safety.last_check = now - 1
            app.camera.set(detected=True, x=0)
            app.tick(now)
            self.assertTrue(app.motors.inhibited)
            self.assertEqual(app.motors.output, STOP)
        finally:
            app.close()

    def test_blocked_range_never_holds_safety_loop(self):
        release = threading.Event()
        class BlockingSource(MockSensors):
            def read_range(self):
                release.wait(1)
                return 0.9
        source = BlockingSource()
        ranges = RangeWorker(source, Config())
        ranges.start()
        try:
            self.assertFalse(ranges.snapshot().valid)
            motor = MotorController(MockMotorDriver(), Config())
            safety = SafetyMonitor(motor, source, ranges,
                                   Box(Person(True, 0, time.monotonic(), True)), Config())
            started = time.monotonic()
            self.assertFalse(safety.check())
            self.assertLess(time.monotonic() - started, 0.1)
            self.assertTrue(motor.inhibited)
        finally:
            release.set()
            ranges.close()

    def test_main_exception_stops_output(self):
        app = Application(Config(), headless=True)
        try:
            app.start()
            app.motors.arm(time.monotonic())
            with patch.object(app.companion, 'update', side_effect=RuntimeError('injected')):
                with self.assertRaises(RuntimeError):
                    try:
                        app.tick(time.monotonic())
                    finally:
                        app.close()
            self.assertEqual(app.motors.driver.output, STOP)
        finally:
            app.close()

    def test_headless_cli_smoke_and_hardware_refusal(self):
        root = Path(__file__).resolve().parents[1]
        result = subprocess.run([sys.executable, 'main.py', '--headless', '--duration', '0.15'],
                                cwd=root, capture_output=True, text=True, timeout=5)
        self.assertEqual(result.returncode, 0, result.stderr)
        result = subprocess.run([sys.executable, 'main.py', '--hardware', '--headless'],
                                cwd=root, capture_output=True, text=True, timeout=5)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('Confirm a compatible', result.stderr)

    def test_config_rejects_unsafe_settings(self):
        for c in (Config(sensor_hz=0), Config(near_m=2), Config(forward_speed=2)):
            with self.assertRaises(ValueError):
                c.validate()
        with self.assertRaises(ValueError):
            Config().validate(hardware=True)
        self.assertEqual(load_config().left_pins, [])


if __name__ == '__main__':
    unittest.main()


class EdgeHoldAndRampTests(unittest.TestCase):
    """2026-12-01: crisp edge handling on the AA pack + smooth (non-safety) starts and stops."""
    def make(self, **kw):
        from deskbuddy.motors import MotorController, MockMotorDriver
        c = Config(**kw)
        m = MotorController(MockMotorDriver(), c, now=0)
        m.arm(0)
        return m

    def test_forward_stays_blocked_briefly_after_a_front_edge_clears(self):
        m = self.make(edge_hold_seconds=1.0, acceleration=100)
        m.set_edges(True, False)
        m.set_edges(False, False)                       # flicker: sensor sees table again
        m.command(Motion(.5, .5), 0.05)
        self.assertEqual(m.output, STOP)                # still blocked toward the edge
        m.command(Motion(-.5, -.5), 0.1)
        self.assertLess(m.output.left, 0)               # backing away is allowed

    def test_no_hold_by_default(self):
        m = self.make(acceleration=100)
        m.set_edges(True, False)
        m.set_edges(False, False)
        m.command(Motion(.5, .5), 0.05)
        self.assertGreater(m.output.left, 0)

    def test_backing_away_from_an_edge_skips_the_ramp(self):
        m = self.make(acceleration=2.0, deceleration=4.0)
        m.set_edges(True, False)
        m.command(Motion(-.75, -.75), 0.05)
        self.assertAlmostEqual(m.output.left, -m.speed_limit)   # at once (not ramped), capped by the wheel speed level

    def test_deceleration_ramps_normal_stops_but_edges_stop_instantly(self):
        m = self.make(acceleration=100, deceleration=4.0)
        m.command(Motion(.5, .5), 0.05)
        self.assertAlmostEqual(m.output.left, .5)
        m.command(STOP, 0.1)                            # normal stop: eases down (4/s)
        self.assertTrue(0 < m.output.left < .5)
        m.set_edges(True, False)                        # cliff: instant, whatever the ramp
        self.assertEqual(m.output, STOP)

    def test_front_edge_reverses_from_the_interrupt_itself(self):
        # 2026-12-01: brake-then-wait-for-the-follower (~0.1 s) still let it reach the lip
        import time
        m = self.make(acceleration=100, edge_reflex_seconds=0.3, edge_reflex_power=0.8)
        m.command(Motion(.55, .55), 0.05)
        m.set_edges(True, False)                        # the cliff callback, no command in between
        self.assertEqual(m.output, Motion(-.8, -.8))    # already reversing
        m.set_edges(False, False)                       # sensor back over the table
        m.command(Motion(.55, .55), time.monotonic())   # a stale 'forward' can't cut the reflex short
        self.assertEqual(m.output, Motion(-.8, -.8))

    def test_reflex_ends_then_commands_resume(self):
        m = self.make(acceleration=100, edge_reflex_seconds=0.3)
        m.command(Motion(.5, .5), 0.05)
        m.set_edges(True, False)
        m.reflex_until = 0                              # reflex time is over
        m.command(STOP, 1.0)
        self.assertEqual(m.output, STOP)

    def test_back_edge_while_reversing_drives_forward(self):
        m = self.make(acceleration=100, edge_reflex_seconds=0.3, edge_reflex_power=0.8)
        m.command(Motion(-.5, -.5), 0.05)
        m.set_edges(False, True)
        self.assertEqual(m.output, Motion(.8, .8))

    def test_no_reflex_when_not_driving_into_it_or_lifted(self):
        m = self.make(acceleration=100, edge_reflex_seconds=0.3)
        m.set_edges(True, False)                        # parked at the edge (e.g. put down there)
        self.assertEqual(m.output, STOP)
        m = self.make(acceleration=100, edge_reflex_seconds=0.3)
        m.command(Motion(.5, .5), 0.05)
        m.set_edges(True, True)                         # lifted: no reflex, just stop
        self.assertEqual(m.output, STOP)

    def test_reflex_stops_if_the_other_edge_appears(self):
        m = self.make(acceleration=100, edge_reflex_seconds=0.3)
        m.command(Motion(.5, .5), 0.05)
        m.set_edges(True, False)
        self.assertLess(m.output.left, 0)
        m.set_edges(False, True)                        # backed onto a rear edge
        self.assertEqual(m.output, STOP)

    def escape(self):
        return self.make(acceleration=100, edge_reflex_seconds=0.2, edge_reflex_power=0.8,
                         edge_backoff_seconds=1.0, edge_forward_seconds=0.5, edge_backoff_power=0.7,
                         edge_hold_seconds=1.0)

    def test_front_edge_full_sequence_for_any_movement(self):
        # 2026-12-01: the edge test's sequence for EVERY move (manual drive, wiggle, ...): jump back,
        # then keep reversing at 0.7 even though the caller still asks to go forward / stop
        import time
        m = self.escape()
        m.command(Motion(.55, .55), 0.05)
        m.set_edges(True, False)
        self.assertEqual(m.output, Motion(-.8, -.8))                  # jump
        m.set_edges(False, False)
        m.reflex_until = 0                                            # jump over
        m.command(Motion(.7, .7), time.monotonic())                   # e.g. manual forward still held
        self.assertEqual(m.output, Motion(-.7, -.7))                  # still backing off
        m.command(STOP, time.monotonic())
        self.assertEqual(m.output, Motion(-.7, -.7))
        m.escape_until = 0                                            # 1 s over
        m.command(STOP, time.monotonic())
        self.assertEqual(m.output, STOP)

    def test_front_back_off_stops_at_a_back_edge(self):
        m = self.escape()
        m.command(Motion(.55, .55), 0.05)
        m.set_edges(True, False)
        m.set_edges(False, False)
        m.reflex_until = 0
        m.set_edges(False, True)                                      # reversed onto the far edge
        self.assertEqual(m.output, STOP)                              # stop: no bounce forward
        import time
        m.command(Motion(-.7, -.7), time.monotonic())
        self.assertEqual(m.output, STOP)

    def test_back_edge_moves_forward_for_half_a_second(self):
        import time
        m = self.escape()
        m.command(Motion(-.55, -.55), 0.05)
        m.set_edges(False, True)
        self.assertEqual(m.output, Motion(.8, .8))
        self.assertAlmostEqual(m.escape_until - m.reflex_until, 0.3, places=2)   # 0.5 s total
        m.reflex_until = 0
        m.command(STOP, time.monotonic())
        self.assertEqual(m.output, Motion(.7, .7))

    def test_emergency_stop_cancels_the_reflex(self):
        m = self.make(acceleration=100, edge_reflex_seconds=0.3)
        m.command(Motion(.5, .5), 0.05)
        m.set_edges(True, False)
        m.emergency_stop()
        self.assertEqual(m.output, STOP)

