import time
import unittest
from unittest.mock import patch

from deskbuddy.attention import AttentionCoach
from deskbuddy.camera import Person
from deskbuddy.config import Config
from deskbuddy.main import Application
from deskbuddy.motors import STOP


class AttentionTests(unittest.TestCase):
    def setUp(self):
        self.coach = AttentionCoach(Config(attention_grace_seconds=3, attention_nudge_seconds=10))

    def update(self, now, face=False, detected=True, valid=True, paused=False, focusing=True):
        return self.coach.update(Person(detected, 0, now, valid, face), focusing=focusing, paused=paused, now=now)

    def test_grace_period_cooldown_and_recovery(self):
        self.assertIsNone(self.update(0))
        self.assertIsNone(self.update(2.9))
        self.assertIsNotNone(self.update(3))
        self.assertIsNone(self.update(8))
        self.assertIsNotNone(self.update(13))
        self.update(14, face=True)
        self.assertEqual(self.coach.status, 'visible')
        self.assertIsNone(self.coach.missing_since)
        self.assertEqual(self.coach.nudges, 2)

    def test_camera_failure_is_unknown_and_never_a_distraction_claim(self):
        self.update(0)
        self.assertIsNone(self.update(10, valid=False))
        self.assertEqual(self.coach.status, 'unknown')
        self.assertIsNone(self.coach.missing_since)
        self.assertIsNone(self.coach.update(Person(True, 0, 1, True, True), focusing=True, paused=False, now=10))
        self.assertEqual(self.coach.status, 'unknown')

    def test_pause_snooze_disable_and_break_suppress_nudges(self):
        for kwargs in ({'paused':True}, {'focusing':False}):
            self.update(0)
            self.assertIsNone(self.update(20, **kwargs))
            self.assertIsNone(self.coach.missing_since)
        self.coach.snooze_until = 100
        self.assertIsNone(self.update(25))
        self.assertEqual(self.coach.status, 'snoozed')
        self.coach.enabled = False
        self.assertIsNone(self.update(200))
        self.assertEqual(self.coach.status, 'off')


class ManualDriveTests(unittest.TestCase):
    def setUp(self):
        self.app = Application(Config(safe_settle=.02), headless=True, mute=True)
        self.app.start()
        self.app.follow = False
        time.sleep(.06)

    def tearDown(self):
        self.app.close()

    def test_latch_release_expiry_and_proximity(self):
        with self.assertRaises(ValueError):
            self.app.drive('up', time.monotonic())
        self.assertTrue(self.app.safety.reset())
        self.app.drive('up', time.monotonic(), .15)
        self.app.tick(time.monotonic())
        time.sleep(.025)
        self.app.tick(time.monotonic())
        self.assertGreater(self.app.motors.output.left, 0)
        self.app.drive('stop', time.monotonic())
        self.assertEqual(self.app.motors.output, STOP)
        self.app.drive('up', time.monotonic(), .15)
        # Keep the control heartbeat healthy while the browser's lease expires.
        until = time.monotonic()+.36
        while time.monotonic()<until:
            self.app.tick(time.monotonic())
            time.sleep(.015)
        self.assertEqual(self.app.motors.output, STOP)
        self.assertFalse(self.app.follow)
        self.app.sensors.set(distance=.3)
        time.sleep(.06)
        with self.assertRaises(ValueError):
            self.app.drive('up', time.monotonic())

    def test_hardware_path_uses_same_controller_and_rear_guard(self):
        self.assertTrue(self.app.safety.reset())
        # Emulate hardware policy while retaining mock outputs; no GPIO is accessed.
        self.app.hardware = True
        with self.assertRaisesRegex(ValueError, 'rear'):
            self.app.drive('down', time.monotonic())
        self.app.drive('up', time.monotonic(), .1)
        self.assertGreater(self.app.manual_until, time.monotonic())
        self.app.drive('stop', time.monotonic())
        with self.assertRaises(ValueError):
            self.app.drive('up', time.monotonic(), .9)

    def test_ir_obstacle_stops_and_latches_manual_drive(self):
        self.assertTrue(self.app.safety.reset())
        self.app.drive('up', time.monotonic(), .15)
        self.app.tick(time.monotonic())
        self.app.sensors.set(obstacle=True)
        until=time.monotonic()+.15
        while not self.app.motors.inhibited and time.monotonic()<until:
            time.sleep(.005)
        self.assertTrue(self.app.motors.inhibited)
        self.assertEqual(self.app.motors.output, STOP)
        self.assertIn('IR obstacle', self.app.safety.reason)
        self.assertFalse(self.app.safety.reset())

    def test_invalid_ir_reading_and_missing_configured_ir_inhibit(self):
        self.assertTrue(self.app.safety.reset())
        with patch.object(self.app.sensors, 'read_ir', return_value={'front_left':None}):
            self.assertFalse(self.app.safety.check())
        self.app.config.ir_pins={'front_left':12}
        with patch.object(self.app.sensors, 'read_ir', return_value={}):
            self.assertFalse(self.app.safety.check())
        self.assertTrue(self.app.motors.inhibited)


if __name__ == '__main__':
    unittest.main()
