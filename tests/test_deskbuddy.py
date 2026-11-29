"""DeskBuddy integration: use cases, follower, directional cliffs, ported hardware adapters."""
import os
from types import SimpleNamespace
import time
import unittest
from unittest.mock import MagicMock, patch

from deskbuddy.behaviors import Companion, State
from deskbuddy.camera import Person
from deskbuddy.config import Config, load_config
from deskbuddy.follow import Follower, PEEK, SEARCH_LOOKS
from deskbuddy.motors import MockMotorDriver, MotorController, Motion, STOP
from deskbuddy.safety import SafetyMonitor
from deskbuddy.sensors import SensorReading
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class UseCaseTests(unittest.TestCase):
    def setUp(self):
        self.c = Config(focus_seconds=10, break_seconds=20, celebration_seconds=2, greeting_seconds=1,
                        away_seconds=5, sleep_seconds=30, break_alert_seconds=6, break_alert_interval=1.5)
        self.pet = Companion(self.c, 0)

    def test_presence_waiting_then_welcome_back(self):
        self.pet.update(True, 0)
        self.assertEqual(self.pet.state, State.GREETING)
        self.pet.update(True, 1)
        self.assertEqual(self.pet.state, State.IDLE)
        self.pet.update(False, 2)
        self.pet.update(False, 6.9)
        self.assertEqual(self.pet.state, State.IDLE)
        self.pet.update(False, 7.1)
        self.assertEqual(self.pet.state, State.WAITING)
        self.pet.update(True, 8)
        self.assertEqual(self.pet.state, State.GREETING)
        self.assertEqual(self.pet.greeting_kind, 'welcome back')

    def test_idle_gradually_sleeps(self):
        self.pet.update(True, 0)
        self.pet.update(True, 1)
        self.pet.update(False, 1.5)
        self.pet.update(False, 6.6)
        self.assertEqual(self.pet.state, State.WAITING)
        self.pet.update(False, 31.1)
        self.assertEqual(self.pet.state, State.SLEEPING)

    def test_focus_celebrate_break_reminder_until_acknowledged(self):
        self.pet.interact('focus', 0)
        self.assertEqual(self.pet.state, State.FOCUS)
        self.pet.update(True, 10)
        self.assertEqual(self.pet.state, State.CELEBRATION)
        self.pet.update(True, 12)
        self.assertEqual(self.pet.state, State.BREAK)
        self.pet.drain_sounds()
        self.pet.update(True, 13.6)
        self.assertEqual(self.pet.drain_sounds(), ['break_alert'])   # reminder repeats
        self.assertIn('acknowledged', self.pet.tap(2, 14))
        self.assertFalse(self.pet.alert_active(14))
        self.pet.update(True, 16)
        self.assertNotIn('break_alert', self.pet.drain_sounds())
        self.assertEqual(self.pet.state, State.BREAK)

    def test_break_reminder_gives_up_after_limit(self):
        self.pet.interact('focus', 0)
        self.pet.update(True, 10)
        self.pet.update(True, 12)
        self.assertTrue(self.pet.alert_active(17.9))
        self.assertFalse(self.pet.alert_active(18.1))

    def test_reset_focus_does_not_celebrate(self):
        self.pet.interact('focus', 0)
        self.pet.transition(State.IDLE, 3)
        self.pet.update(True, 20)
        self.assertEqual(self.pet.sessions, 0)
        self.assertNotEqual(self.pet.state, State.CELEBRATION)

    def test_tap_reactions(self):
        self.pet.tap(1, 0)
        self.assertEqual((self.pet.state, self.pet.reaction), (State.GREETING, 'surprised'))
        self.pet.tap(1, 3)
        self.assertEqual(self.pet.reaction, 'happy')
        self.pet.tap(2, 4)
        self.assertEqual(self.pet.reaction, 'excited')
        self.pet.tap(3, 5)
        self.assertIn('purr', self.pet.drain_sounds())

    def test_repeated_focus_rounds_then_final_celebration(self):
        c = Config(focus_seconds=10, break_seconds=20, celebration_seconds=2, greeting_seconds=1,
                   away_seconds=500, sleep_seconds=900, break_alert_seconds=6, focus_repeats=2)
        pet = Companion(c, 0)
        pet.interact('focus', 0)
        self.assertEqual((pet.state, pet.cycle, pet.cycles), (State.FOCUS, 1, 2))
        pet.update(True, 10); self.assertEqual(pet.state, State.CELEBRATION)    # each focus still celebrates
        pet.update(True, 12); self.assertEqual(pet.state, State.BREAK)
        pet.update(True, 32)
        self.assertEqual((pet.state, pet.cycle), (State.FOCUS, 2))              # break -> next focus round
        self.assertAlmostEqual(pet.timer.remaining(32), 10)
        pet.update(True, 42); pet.update(True, 44); self.assertEqual(pet.state, State.BREAK)
        pet.update(True, 64)
        self.assertEqual((pet.state, pet.series_completed), (State.CELEBRATION, 1))  # last break: celebrate
        pet.update(True, 66)
        self.assertEqual((pet.state, pet.cycle, pet.sessions), (State.IDLE, 0, 2))

    def test_single_focus_ends_idle_and_reset_cancels_a_series(self):
        pet = Companion(Config(focus_seconds=10, break_seconds=20, celebration_seconds=2, focus_repeats=1), 0)
        pet.interact('focus', 0); pet.update(True, 10); pet.update(True, 12); pet.update(True, 32)
        self.assertEqual((pet.state, pet.series_completed), (State.IDLE, 0))     # one round: no extra party
        series = Companion(Config(focus_seconds=10, break_seconds=20, focus_repeats=3), 0)
        series.interact('focus', 0)
        series.transition(State.IDLE, 5)                                         # website Reset
        self.assertEqual((series.cycle, series.cycles), (0, 1))

    def test_study_time_goal_uses_complete_cycles(self):
        pet = Companion(Config(focus_seconds=1500, break_seconds=300, focus_goal_seconds=18000),0)
        pet.interact('focus',0)
        self.assertEqual(pet.cycles,10)
        other = Companion(Config(focus_seconds=1800, break_seconds=300, focus_goal_seconds=18000),0)
        other.interact('focus',0)
        self.assertEqual(other.cycles,9)  # 5h15m: complete cycles cover the five-hour goal

    def test_active_plan_keeps_lengths_and_count_after_settings_change(self):
        c = Config(focus_seconds=10, break_seconds=5, focus_repeats=2, celebration_seconds=1)
        pet = Companion(c,0);pet.interact('focus',0)
        c.focus_seconds, c.break_seconds, c.focus_repeats = 100,50,3
        pet.update(True,10);pet.update(True,11)
        self.assertEqual(pet.timer.total_seconds,5)
        pet.timer.pause(12)
        self.assertFalse(pet.alert_active(12))
        pet.update(True,100)
        self.assertEqual((pet.state,pet.cycle),(State.BREAK,1))
        pet.timer.resume(100);pet.update(True,104)
        self.assertEqual((pet.state,pet.cycle,pet.cycles),(State.FOCUS,2,2))
        self.assertEqual(pet.timer.total_seconds,10)

    def test_two_or_three_taps_acknowledge_the_break_alert(self):
        for taps in (2, 3):
            pet = Companion(self.c, 0)
            pet.interact('focus', 0)
            pet.update(True, 10)
            pet.update(True, 12)
            self.assertTrue(pet.alert_active(13))
            self.assertIn('acknowledged', pet.tap(taps, 13))
            self.assertFalse(pet.alert_active(13))

    def test_starts_asleep_until_person_tap_or_robot_button(self):
        self.assertEqual(self.pet.state, State.SLEEPING)
        self.pet.update(False, 100)
        self.assertEqual(self.pet.state, State.SLEEPING)          # nobody: keeps sleeping
        self.assertTrue(self.pet.wake(101))                        # website Stop/Start robot
        self.assertEqual(self.pet.state, State.GREETING)
        self.assertFalse(self.pet.wake(102))                       # already awake: no-op


def person(x=0.0, t=0.0, detected=True, width=0.1, kind='face'):
    return Person(detected, x, t, True, detected, width if detected else 0, kind if detected else '')


def reading(d, t=0.0):
    return SensorReading(d, t, True)


class FollowerTests(unittest.TestCase):
    def setUp(self):
        self.c = Config(follow_target_m=0.25, search_timeout=5)
        self.f = Follower(self.c)

    def test_drives_curving_toward_person_and_stops_at_target(self):
        self.f.start('follow', 0)
        m = self.f.update(person(-0.4, 0.1), reading(0.9, 0.1), 0.1)
        self.assertGreater(m.left, 0)
        self.assertGreater(m.right, m.left)             # person on the left: left wheel slower
        m = self.f.update(person(0.0, 0.2), reading(0.2, 0.2), 0.2)
        self.assertEqual(m, STOP)
        self.assertIn(('reached', 'Reached you.'), self.f.drain_events())

    def test_far_off_centre_turns_in_place_then_drives(self):
        self.f.start('follow', 0)
        m = self.f.update(person(-0.73, 0.1), reading(0.75, 0.1), 0.1)
        self.assertEqual(m.left, -m.right)                 # both wheels: pivot toward the person
        self.assertGreater(m.right, 0)
        t = 1.0                                            # after the pulse + settle
        m = self.f.update(person(-0.3, t), reading(0.75, t), t)
        self.assertTrue(0 < m.left < m.right)              # nearly centred: drive, curving left

    def test_curves_harder_and_slows_when_off_centre(self):
        self.f.start('follow', 0)
        centred = self.f.update(person(0.0, 0.1), reading(0.9, 0.1), 0.1)
        self.assertEqual(centred.left, centred.right)
        off = self.f.update(person(0.3, 0.2), reading(0.9, 0.2), 0.2)
        self.assertGreater(off.left, 0)
        self.assertLess(off.right, 0.3 * off.left)          # person right: right wheel nearly stopped
        self.assertGreater(off.right, 0)                    # ...but never reverses or fully stops

    def test_lost_off_the_side_while_driving_turns_that_way(self):
        self.f.start('follow', 0)
        self.f.update(person(0.35, 0.1), reading(0.9, 0.1), 0.1)
        m = self.f.update(person(t=0.2, detected=False), reading(0.9, 0.2), 0.2)
        self.assertTrue(m.left > 0 > m.right)               # spin right, toward where they vanished
        self.assertEqual(self.f.status, 'turning to you')

    def test_stops_when_driving_on_a_held_box(self):
        self.f.start('follow', 0)
        self.assertNotEqual(self.f.update(person(0.1, 0.1), reading(0.9, 0.1), 0.1), STOP)
        held = lambda t: Person(True, 0.1, t, True, False, 0.1, 'face', False)
        self.assertNotEqual(self.f.update(held(0.4), reading(0.9, 0.4), 0.4), STOP)   # brief hold: keep going
        self.assertEqual(self.f.update(held(0.8), reading(0.9, 0.8), 0.8), STOP)      # too long: stop and look
        self.assertEqual(self.f.status, 'checking')
        self.assertNotEqual(self.f.update(person(0.1, 1.0), reading(0.9, 1.0), 1.0), STOP)

    def test_never_turns_on_a_held_box(self):
        self.f.start('follow', 0)
        held = Person(True, -0.8, 0.1, True, False, 0.1, 'side', False)
        self.assertEqual(self.f.update(held, reading(0.9, 0.1), 0.1), STOP)
        self.assertEqual(self.f.status, 'checking')
        turn = self.f.update(person(-0.8, 0.2), reading(0.9, 0.2), 0.2)
        self.assertEqual(turn.left, -turn.right)            # a fresh sighting: now it turns

    def test_whole_body_box_uses_its_own_arrival_width(self):
        self.f.start('follow', 0)
        body = lambda w, t: Person(True, 0.0, t, True, False, w, 'person', True)
        self.assertNotEqual(self.f.update(body(0.6, .1), reading(1.5, .1), .1), STOP)   # a face this wide = arrived,
        self.assertEqual(self.f.update(body(0.85, .2), reading(1.5, .2), .2), STOP)     # a body only when it fills the frame
        self.assertEqual(self.f.stay, 'reached')

    def test_stops_at_twenty_centimetres(self):
        f = Follower(Config(follow_target_m=0.20))
        f.start('follow', 0)
        self.assertNotEqual(f.update(person(0, .1), reading(0.22, .1), .1), STOP)
        self.assertEqual(f.update(person(0, .2), reading(0.19, .2), .2), STOP)

    def test_big_face_counts_as_arrived(self):
        self.f.start('come', 0)
        self.assertEqual(self.f.update(person(0, .1, width=.6), reading(1.5, .1), .1), STOP)
        self.assertFalse(self.f.active)
        self.assertEqual(self.f.drain_events()[-1][0], 'reached')

    def test_searches_in_pulses_when_nobody_is_seen(self):
        self.f.start('follow', 0)
        t = 0.0
        for i in range(SEARCH_LOOKS):
            t += 0.1
            self.assertEqual(self.f.update(person(t=t, detected=False), reading(1.0, t), t), STOP)
        t += 0.1
        turn = self.f.update(person(t=t, detected=False), reading(1.0, t), t)
        self.assertNotEqual(turn, STOP)
        self.assertEqual(turn.left, -turn.right)         # turning in place, never driving blind
        self.assertEqual(self.f.update(person(t=t + .05, detected=False), reading(1, t), t + .05), turn)

    def test_peeks_left_and_right_before_searching(self):
        self.f.start('follow', 0)
        t, turns = 0.0, []
        while len(turns) < len(PEEK) + 1 and t < 30:
            t += 0.05
            m = self.f.update(person(t=t, detected=False), reading(1.0, t), t)
            if m != STOP and (not turns or turns[-1][1] < t - 0.06):
                turns.append((m, t))
            elif m != STOP:
                turns[-1] = (m, t)
        spins = [m for m, _ in turns]
        left, right = spins[0], spins[1]
        self.assertEqual(left, Motion(-right.left, -right.right))          # one way, then the other
        self.assertEqual(spins[:len(PEEK)], [left, right, right, left])    # left, centre, right, centre
        self.assertEqual(self.f.status, 'searching')                       # then the normal search

    def test_seeing_someone_during_peek_stops_it(self):
        self.f.start('come', 0)
        t = 0.0
        for _ in range(SEARCH_LOOKS + 1):
            t += 0.1
            m = self.f.update(person(t=t, detected=False), reading(1.0, t), t)
        self.assertEqual(self.f.status, 'peeking')
        t = 2.0                                                              # after the peek turn settles
        m = self.f.update(person(0.0, t), reading(1.0, t), t)
        self.assertTrue(m.left > 0 and m.right > 0)                          # straight to them
        self.assertEqual(self.f.peek, [])

    def test_search_gives_up(self):
        self.f.start('follow', 0)
        t = 0.0
        while self.f.active and t < 30:
            t += 0.1
            self.f.update(person(t=t, detected=False), reading(1.0, t), t)
        self.assertFalse(self.f.active)
        self.assertEqual(self.f.drain_events()[-1][0], 'lost')

    def test_front_edge_backs_off_then_only_faces(self):
        self.f.start('follow', 0)
        self.f.update(person(0, .1), reading(1.0, .1), .1)
        back = self.f.update(person(0, .2), reading(1.0, .2), .2, front_edge=True)
        self.assertTrue(back.left < 0 and back.right < 0)
        self.assertEqual(self.f.stay, 'edge')
        t = 2.0   # after the back-off and settle
        m = self.f.update(person(0.0, t), reading(1.0, t), t)
        self.assertEqual(m, STOP)                         # centred: stays, does not drive again
        m = self.f.update(person(0.8, t + .1), reading(1.0, t + .1), t + .1)
        self.assertEqual(m.left, -m.right)                # off to the side: turn to face only

    def test_wiggle_and_turn_invert(self):
        self.f.start('wiggle', 0)
        first = self.f.update(person(), reading(1), 0)
        self.assertTrue(first.left < 0 < first.right)
        inverted = Follower(Config(turn_invert=True))
        inverted.start('follow', 0)
        m = inverted.update(person(-0.4, .1), reading(.9, .1), .1)
        self.assertGreater(m.left, m.right)


class DirectionalCliffTests(unittest.TestCase):
    def make(self, **kw):
        c = Config(cliff_mode='directional', safe_settle=.01, **kw)
        motors = MotorController(MockMotorDriver(), c)
        sensors = SimpleNamespace(edges={'front_left': False, 'front_right': False, 'rear_left': False, 'rear_right': False},
                                  read_ir=lambda: {})
        sensors.read_cliffs = lambda: dict(sensors.edges)
        ranges = SimpleNamespace(snapshot=lambda: SensorReading(1.0, time.monotonic(), True))
        camera = SimpleNamespace(snapshot=lambda: Person(False, 0, time.monotonic(), True))
        return c, motors, sensors, SafetyMonitor(motors, sensors, ranges, camera, c)

    def test_front_edge_blocks_only_forward(self):
        c, motors, sensors, safety = self.make()
        safety.check(); time.sleep(.02)
        self.assertTrue(safety.reset())
        motors.command(Motion(1, 1), time.monotonic())
        sensors.edges['front_left'] = True
        self.assertTrue(safety.check())                  # not a latched fault
        self.assertEqual(motors.output, STOP)            # but forward braked at once
        motors.command(Motion(.5, .5), time.monotonic())
        self.assertEqual(motors.output, STOP)
        motors.command(Motion(-.5, -.5), time.monotonic())
        self.assertLess(motors.output.left, 0)           # backing away is allowed
        sensors.edges['rear_right'] = True
        safety.check()
        self.assertEqual(motors.output, STOP)
        self.assertIn('lifted', safety.reason)

    def test_auto_rearm_but_operator_stop_latches(self):
        c, motors, sensors, safety = self.make(auto_rearm=True)
        safety.check(); time.sleep(.02); safety.check()
        self.assertEqual(safety.reason, '')
        self.assertFalse(motors.inhibited)
        safety.trip('Operator emergency stop', latch=True)
        time.sleep(.02); safety.check()
        self.assertTrue(motors.inhibited)
        time.sleep(.02)
        self.assertTrue(safety.reset())


class ApplicationTests(unittest.TestCase):
    def setUp(self):
        from deskbuddy.main import Application
        self.app = Application(Config(safe_settle=.02, focus_seconds=.2, break_seconds=5,
                                      celebration_seconds=.1, presence_range_m=.8), headless=True, mute=True)
        self.app.start()
        time.sleep(.05)

    def tearDown(self):
        self.app.close()

    def tick_for(self, seconds):
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            self.app.tick(time.monotonic())
            time.sleep(.01)

    def test_approach_display_follows_motor_output_and_stops_on_safety_inhibit(self):
        a = self.app
        self.assertTrue(a.safety.reset())
        def approach(*args, **kwargs):
            a.follower.driving = True
            return Motion(.2,.2)
        a.follow = True
        with patch.object(a.follower,'update',side_effect=approach):
            self.tick_for(.03)
            self.assertTrue(a.companion.approaching)
            a.safety.trip('Operator emergency stop')
            self.tick_for(.02)
            self.assertEqual(a.motors.output,STOP)
            self.assertFalse(a.companion.approaching)

    def test_double_tap_acknowledges_break_and_triple_tap_purrs(self):
        a = self.app
        a.companion.interact('focus', time.monotonic())
        self.tick_for(.45)
        self.assertEqual(a.companion.state, State.BREAK)
        self.assertTrue(a.companion.alert_active(time.monotonic()))
        a.sensors.set(taps=2)
        self.tick_for(.03)
        self.assertFalse(a.companion.alert_active(time.monotonic()))
        self.assertTrue(any('acknowledged' in e['message'] for e in a.events))

    def test_double_tap_in_focus_snoozes_checkins(self):
        a = self.app
        a.companion.interact('focus', time.monotonic())
        a.companion.config.focus_seconds = 100
        a.companion.timer.start(100, time.monotonic())
        a.sensors.set(taps=2)
        self.tick_for(.03)
        self.assertGreater(a.attention.snooze_until, time.monotonic() + 200)

    def test_proximity_sensor_wakes_sleeping_cat(self):
        a = self.app
        a.camera.set(detected=False)
        a.companion.transition(State.SLEEPING, time.monotonic())
        a.started_at -= 10                                          # past the startup settle time
        a.sensors.set(distance=1.5)
        time.sleep(.1)
        self.tick_for(.1)
        self.assertEqual(a.companion.state, State.SLEEPING)
        a.sensors.set(distance=.5)
        time.sleep(.1)
        self.tick_for(.4)                                           # needs 2 readings in a row
        self.assertEqual(a.companion.state, State.GREETING)

    def test_distance_sensor_ignores_startup_and_single_blips(self):
        a = self.app
        a.camera.set(detected=False)
        a.companion.transition(State.SLEEPING, time.monotonic())
        a.sensors.set(distance=1.5)
        self.tick_for(.1)
        a.sensors.set(distance=.5)
        self.tick_for(.4)
        self.assertEqual(a.companion.state, State.SLEEPING)        # first 5 s after startup: ignored
        a.started_at -= 10
        stamp = [100.0]
        def one(d):
            stamp[0] += 1
            now = time.monotonic()
            return a._proximity_arrival(SensorReading(d, now, True), now)
        a.last_moving = -1e9
        self.assertFalse(one(2.0))
        self.assertFalse(one(.5))                                  # one near echo: a blip
        self.assertFalse(one(2.0))
        self.assertFalse(one(.5))
        self.assertTrue(one(.5))                                   # two in a row: an arrival

    def test_far_away_person_does_not_wake_or_keep_the_cat_awake(self):
        a = self.app
        a.companion.transition(State.SLEEPING, time.monotonic())
        a.camera.set(detected=True, width=.05)
        a.camera.snapshot = lambda: Person(True, 0.0, time.monotonic(), True, False, .05, 'person')
        self.tick_for(.2)
        self.assertEqual(a.companion.state, State.SLEEPING)        # tiny box across the room
        a.camera.snapshot = lambda: Person(True, 0.0, time.monotonic(), True, False, .4, 'person')
        self.tick_for(.2)
        self.assertEqual(a.companion.state, State.GREETING)        # someone at the desk

    def test_follow_comes_over_when_break_starts(self):
        a = self.app
        self.assertTrue(a.safety.reset())
        a.follow = True
        a.companion.interact('focus', time.monotonic())
        self.tick_for(.25)
        self.assertEqual(a.follower.mission, 'wiggle')   # celebration dance
        self.tick_for(.4)
        self.assertEqual(a.companion.state, State.BREAK)
        self.assertIn(a.follower.mission, ('come', None))


class HardwareAdapterTests(unittest.TestCase):
    def fake_gpio(self):
        devices = []

        def pwm(pin, frequency=None):
            d = SimpleNamespace(pin=pin, value=0.0, close=MagicMock())
            devices.append(d)
            return d
        return devices, SimpleNamespace(PWMOutputDevice=pwm)

    def test_trimmed_driver_trim_min_duty_kick_and_brake(self):
        devices, gpio = self.fake_gpio()
        clock = [0.0]
        with patch.dict('sys.modules', {'gpiozero': gpio}):
            from deskbuddy.hardware import TrimmedL298NDriver
            c = load_config(ROOT / 'config.deskbuddy.json')
            d = TrimmedL298NDriver(c, clock=lambda: clock[0])
        en, in1, in2, in3, in4 = devices
        clock[0] = 1.0
        d.write(Motion(.5, .5))
        self.assertEqual((in1.value, in3.value), (1.0, c.right_trim))   # kick: full (trimmed) power
        clock[0] = 1.2
        d.write(Motion(.5, .5))
        self.assertAlmostEqual(in1.value, .5)
        self.assertAlmostEqual(in3.value, .5 * c.right_trim)       # right side trimmed
        d.write(Motion(.1, .1))
        self.assertAlmostEqual(in3.value, .3)                      # raised to min duty
        self.assertEqual((in2.value, in4.value, en.value), (0, 0, 1.0))
        d.write(STOP)
        self.assertTrue(all(p.value == 1.0 for p in (in1, in2, in3, in4, en)))   # active brake
        clock[0] = 2.0
        d.write(STOP)
        self.assertTrue(all(p.value == 0 for p in (in1, in2, in3, in4, en)))     # then coast
        d.write(Motion(-.5, .5))
        self.assertEqual((in1.value, in2.value), (0, 1.0))
        self.assertEqual(in3.value, 1.0)                           # turning in place: kick is untrimmed
        clock[0] = 2.5
        d.write(Motion(-.5, .5))
        self.assertAlmostEqual(in2.value, .5)
        self.assertAlmostEqual(in3.value, .5)                      # ...and so is the turn: no right trim

    def test_tap_detector_groups_short_spikes(self):
        from deskbuddy.hardware import TapDetector
        clock = [10.0]
        accel = [[0, 0, 1]]

        class Bus:
            def write_byte_data(self, *a):
                pass

            def read_i2c_block_data(self, addr, reg, n):
                out = []
                for g in accel[0]:
                    v = int(g * 8192) & 0xFFFF
                    out += [v >> 8, v & 0xFF]
                return out
        td = TapDetector(Bus(), Config(), clock=lambda: clock[0])
        td.base = [0, 0, 1]

        def step(dt, value):
            clock[0] += dt
            accel[0] = value
            return td.update()
        groups = []
        for _ in range(2):
            step(.005, [0, 0, 1.6])          # short spike
            groups.append(step(.02, [0, 0, 1])[1])
            step(.2, [0, 0, 1])
        for _ in range(60):
            n = step(.02, [0, 0, 1])[1]
            if n:
                groups.append(n)
        self.assertEqual([g for g in groups if g], [2])
        # a long push (robot moving) is not a tap
        step(.005, [0, 0, 1.6])
        step(.3, [0, 0, 1.6])
        self.assertEqual(step(.6, [0, 0, 1.6])[1], 0)

    def test_hardware_config_is_valid(self):
        c = load_config(ROOT / 'config.deskbuddy.json')
        c.validate(True)
        self.assertEqual(c.cliff_pins, {'front_left': 26, 'front_right': 23, 'rear_left': 21, 'rear_right': 12})


@unittest.skipUnless(__import__('importlib').util.find_spec('pygame'), 'pygame not installed')
class EffectsRenderTests(unittest.TestCase):
    def test_approach_changes_only_movement_clip_and_focus_stays_parked(self):
        os.environ.setdefault('SDL_VIDEODRIVER', 'dummy')
        import pygame
        pygame.display.init()
        pygame.font.init()
        from deskbuddy.catmega_character import CatMegaCharacter
        c = Config()
        cat = CatMegaCharacter(c, ROOT / 'assets/cats')
        surface = pygame.Surface((480,320))
        pet = Companion(c,0)
        try:
            pet.transition(State.IDLE,0)
            cat.draw(pygame,surface,pet,0)
            pet.approaching = True
            cat.draw(pygame,surface,pet,.1)
            self.assertEqual(cat.behavior.animation_name,'approach')
            pet.approaching = False
            cat.draw(pygame,surface,pet,.2)
            self.assertEqual(cat.behavior.animation_name,'idle')
            pet.approaching = True
            pet.transition(State.FOCUS,.3)
            cat.draw(pygame,surface,pet,.3)
            self.assertEqual(cat.behavior.animation_name,'idle')
            pet.phone_check_in = True
            cat.draw(pygame,surface,pet,.4)
            self.assertEqual(cat.behavior.animation_name,'approach')
            pet.approaching = False
            pet.phone_check_in = False
            cat.draw(pygame,surface,pet,.5)
            self.assertEqual(cat.behavior.animation_name,'idle')
        finally:
            pygame.quit()

    def test_every_state_and_reaction_renders(self):
        os.environ.setdefault('SDL_VIDEODRIVER', 'dummy')
        import pygame
        pygame.display.init()
        pygame.font.init()
        from deskbuddy.catmega_character import CatMegaCharacter
        c = Config()
        cat = CatMegaCharacter(c, ROOT / 'assets/cats')
        surface = pygame.Surface((480, 320))
        pet = Companion(c, 0)
        for i, state in enumerate(State):
            pet.transition(state, i)
            for reaction in ('happy', 'surprised', 'excited', 'notice'):
                pet.react(reaction, i)
                cat.draw(pygame, surface, pet, i + .5)
        pygame.quit()


if __name__ == '__main__':
    unittest.main()


class AutonomousPhoneTests(unittest.TestCase):
    """--host lan: any of the Pi's addresses, saved pairings, follow remembered, 4-tap hint."""
    def test_lan_hosts_sessions_follow_and_hint(self):
        import tempfile
        from deskbuddy.web_app import Dashboard, Handler, Server
        with tempfile.TemporaryDirectory() as temp:
            db = Path(temp) / 'robot.sqlite3'
            d = Dashboard(Config(), db)
            server = Server(('0.0.0.0', 0), Handler)
            try:
                server.dashboard = d
                self.assertTrue(server.any_interface and server.lan_enabled)
                with patch.object(server, 'addresses', return_value=['172.20.10.3']):
                    self.assertIn(f'172.20.10.3:{server.server_port}', server.lan_hosts())
                    self.assertNotIn('evil.example:80', server.lan_hosts())
                    self.assertIn('172.20.10.3', server.connect_text())
                    self.assertIn(server.pair_code, server.connect_text())
                status, token = server.pair('172.20.10.5', server.pair_code)
                self.assertEqual(status, 200)
                d.command('/api/robot', {'action': 'follow'})
                self.assertTrue(d.app.follow)
                now = time.monotonic()
                d.app.connect_info = server.connect_text
                self.assertIsNone(d.app.current_hint(now))
                d.app.handle_taps([4], now)
                self.assertIn('code', d.app.current_hint(now))
            finally:
                server.server_close()
                d.close()
            d2 = Dashboard(Config(), db)          # "reboot"
            try:
                self.assertIn(token, d2.load_phone_sessions())
                self.assertTrue(d2.app.follow)
            finally:
                d2.close()
