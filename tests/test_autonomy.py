import unittest

from deskbuddy.autonomy import FacingController
from deskbuddy.camera import Person
from deskbuddy.config import Config
from deskbuddy.motors import STOP
from deskbuddy.sensors import SensorReading


class FacingTests(unittest.TestCase):
    def setUp(self):
        self.config = Config(autonomy_enabled=True, auto_turn_seconds=.6, auto_turn_cooldown=2)
        self.facing = FacingController(self.config)
        self.person = Person(True, .7, 10, True, True)
        self.reading = SensorReading(.9, 10, True)

    def test_turn_is_rotation_only_and_stops_at_center_or_deadline(self):
        self.assertTrue(self.facing.request('arrival', 10))
        motion = self.facing.update(self.person, self.reading, 10.1, permitted=True)
        self.assertGreater(motion.left, 0)
        self.assertEqual(motion.left, -motion.right)
        self.assertEqual(self.facing.update(Person(True, 0, 10.2, True, True), self.reading, 10.2, permitted=True), STOP)
        self.assertFalse(self.facing.request('break', 10.3))
        self.assertTrue(self.facing.request('break', 12.1))
        self.assertEqual(self.facing.update(Person(True, .7, 12.7, True, True), SensorReading(.9, 12.7, True), 12.71, permitted=True), STOP)
        self.assertFalse(self.facing.snapshot(12.71)['active'])

    def test_guard_cancels_instead_of_resuming_after_reset(self):
        self.facing.request('attention', 10)
        self.assertEqual(self.facing.update(self.person, self.reading, 10.1, permitted=False), STOP)
        self.assertEqual(self.facing.update(self.person, self.reading, 10.2, permitted=True), STOP)

    def test_lost_stale_or_near_target_never_moves(self):
        for person, reading in (
            (Person(False, .7, 10, True, False), self.reading),
            (Person(True, .7, 8, True, True), self.reading),
            (Person(True, float('nan'), 10, True, True), self.reading),
            (self.person, SensorReading(.3, 10, True)),
            (self.person, SensorReading(None, 10, False)),
        ):
            with self.subTest(person=person, reading=reading):
                facing=FacingController(self.config)
                facing.request('arrival', 10)
                self.assertEqual(facing.update(person, reading, 10.1, permitted=True), STOP)

    def test_disabled_requires_explicit_operator_request(self):
        facing = FacingController(Config())
        self.assertFalse(facing.request('arrival', 10))
        self.assertTrue(facing.request('operator', 10, explicit=True))

    def test_bad_autonomous_limits_are_rejected(self):
        for config in (Config(auto_turn_seconds=20), Config(auto_turn_speed=.9), Config(auto_turn_cooldown=0), Config(control_hz=True)):
            with self.assertRaises(ValueError):
                config.validate()
