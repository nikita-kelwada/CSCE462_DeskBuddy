"""DeskBuddy integration: use cases, follower, directional cliffs, ported hardware adapters."""
import os
from types import SimpleNamespace
import time
import unittest
from unittest.mock import MagicMock, patch

from deskbuddy.behaviors import Companion, State
from deskbuddy.camera import Person
from deskbuddy.config import Config, load_config
from deskbuddy.follow import Follower, PEEK, SEARCH_LOOKS, DEAD_TURNS_WARN, STEER_RATE, TURN_POWER, AIM_X, EDGE_BACKOFF_POWER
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
        self.assertTrue(self.pet.alert_active(12))
        self.assertIsNone(self.pet.timer.deadline)                   # break waits for the tap
        self.pet.drain_sounds()
        self.pet.update(True, 15.1)
        self.assertEqual(self.pet.drain_sounds(), ['break_alert'])   # cue repeats every 3 s
        self.assertNotIn('acknowledged', self.pet.tap(1, 16))        # one tap (a desk bump) doesn't start it
        self.assertTrue(self.pet.alert_active(16))
        self.assertIn('acknowledged', self.pet.tap(2, 16))           # a double tap does
        self.assertFalse(self.pet.alert_active(16))
        self.assertAlmostEqual(self.pet.timer.remaining(16), 20)     # ...and starts the break timer
        self.pet.update(True, 19)
        self.assertNotIn('break_alert', self.pet.drain_sounds())
        self.assertEqual(self.pet.state, State.BREAK)

    def test_break_reminder_slows_down_but_keeps_waiting_for_the_tap(self):
        self.pet.interact('focus', 0)
        self.pet.update(True, 10)
        self.pet.update(True, 12)
        self.pet.drain_sounds()
        cues = []
        for t in range(13, 60):
            self.pet.update(True, t)
            cues += [t] * self.pet.drain_sounds().count('break_alert')
        self.assertEqual(cues, [15, 18, 28, 38, 48, 58])              # 3 s apart, then every 10 s
        self.assertTrue(self.pet.alert_active(60))                    # never starts without the user
        self.assertEqual(self.pet.state, State.BREAK)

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
        self.assertIn('acknowledged', pet.tap(2, 12))                     # double tap starts the break
        pet.update(True, 32)
        self.assertEqual((pet.state, pet.focus_pending), (State.BREAK, True))   # break over: wait for a tap
        self.assertIn('focus_ready', pet.drain_sounds())
        pet.update(True, 40)
        self.assertEqual(pet.state, State.BREAK)                                # no tap: still waiting
        self.assertNotIn('round 2', pet.tap(1, 40))                             # single tap: still waiting
        self.assertEqual(pet.state, State.BREAK)
        self.assertIn('round 2 of 2', pet.tap(2, 40))                           # double tap: lock back in
        self.assertEqual((pet.state, pet.cycle), (State.FOCUS, 2))
        self.assertAlmostEqual(pet.timer.remaining(40), 10)
        pet.update(True, 50); pet.update(True, 52); self.assertEqual(pet.state, State.BREAK)
        pet.tap(2, 52); pet.update(True, 72)
        self.assertEqual((pet.state, pet.series_completed), (State.CELEBRATION, 1))  # last break: celebrate
        pet.update(True, 74)
        self.assertEqual((pet.state, pet.cycle, pet.sessions), (State.IDLE, 0, 2))

    def test_single_focus_ends_idle_and_reset_cancels_a_series(self):
        pet = Companion(Config(focus_seconds=10, break_seconds=20, celebration_seconds=2, focus_repeats=1), 0)
        pet.interact('focus', 0); pet.update(True, 10); pet.update(True, 12)
        pet.tap(2, 12); pet.update(True, 32)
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
        pet.tap(2,11)                                   # the break starts on the user's double tap
        self.assertEqual(pet.timer.total_seconds,5)
        pet.timer.pause(12)
        self.assertFalse(pet.alert_active(12))
        pet.update(True,100)
        self.assertEqual((pet.state,pet.cycle),(State.BREAK,1))
        pet.timer.resume(100);pet.update(True,104)
        self.assertEqual((pet.state,pet.focus_pending),(State.BREAK,True))   # next round waits for a tap
        pet.tap(2,104)                                  # double tap starts the next round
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


class AutomaticBreakTests(unittest.TestCase):
    def make_break(self):
        pet = Companion(Config(auto_advance_breaks=True, focus_seconds=10, break_seconds=5,
                               celebration_seconds=1, focus_repeats=2), 0)
        pet.interact('focus', 0)
        pet.update(True, 10)
        pet.update(True, 11)
        return pet

    def test_no_tap_still_counts_down_and_resumes_next_focus(self):
        pet = self.make_break()
        self.assertTrue(pet.break_pending)
        self.assertEqual(pet.timer.deadline, 16)
        pet.update(True, 16)
        self.assertEqual((pet.state, pet.cycle), (State.FOCUS, 2))
        self.assertEqual(pet.timer.deadline, 26)

    def test_acknowledgement_does_not_restart_running_or_paused_break(self):
        for paused in (False, True):
            with self.subTest(paused=paused):
                pet = self.make_break()
                if paused:
                    pet.timer.pause(12)
                remaining = pet.timer.remaining(13)
                self.assertTrue(pet.acknowledge(13))
                self.assertFalse(pet.break_pending)
                self.assertEqual(pet.timer.remaining(13), remaining)
                self.assertEqual(pet.timer.paused_remaining is not None, paused)


class FollowerTests(unittest.TestCase):
    def setUp(self):
        self.c = Config(follow_target_m=0.25, search_timeout=5)
        self.f = Follower(self.c)


    @staticmethod
    def settle(f, x, t0, t1, dist=0.9, step=0.1):
        """Feed one fresh frame per `step` s with the person at x: steering eases in (STEER_RATE)."""
        m, t = None, t0
        while t <= t1 + 1e-9:
            m = f.update(person(x, t), reading(dist, t), t)
            t = round(t + step, 6)
        return m
    def test_drives_curving_toward_person_and_stops_at_target(self):
        self.f.start('follow', 0)
        m = self.settle(self.f, -0.2, 0.1, 1.1)
        self.assertGreater(m.left, 0)
        self.assertGreater(m.right, m.left)             # person on the left: left wheel slower
        m = self.f.update(person(0.0, 1.2), reading(0.2, 1.2), 1.2)
        self.assertEqual(m, STOP)
        self.assertIn(('reached', 'Reached you.'), self.f.drain_events())

    def test_far_off_centre_turns_in_place_then_drives(self):
        self.f.start('follow', 0)
        m = self.f.update(person(-0.8, 0.1), reading(0.75, 0.1), 0.1)
        self.assertEqual(m.left, -m.right)                 # both wheels: pivot toward the person
        self.assertGreater(m.right, 0)
        m = self.settle(self.f, -0.2, 1.0, 1.8, dist=0.75)  # after the pulse + settle
        self.assertTrue(0 < m.left < m.right)              # nearly centred: drive, curving left

    def test_keeps_curving_instead_of_stopping_to_turn_while_driving(self):
        # 2026-12-01: stopping to spin at 0.45 off-centre made the approach choppy ('taking turns')
        self.f.start('follow', 0)
        self.f.update(person(-0.2, 0.1), reading(0.9, 0.1), 0.1)        # rolling
        m = self.f.update(person(-0.6, 0.2), reading(0.9, 0.2), 0.2)    # they drift well off-centre
        self.assertTrue(0 < m.left < m.right)              # still driving, curving left harder
        m = self.f.update(person(-0.9, 0.3), reading(0.9, 0.3), 0.3)    # about to leave the frame
        self.assertEqual(m.left, -m.right)                 # only now: turn in place

    def test_one_reading_front_edge_still_backs_off(self):
        # 2026-12-01: an edge seen for one tick at the lip stopped it, then it drove on into the edge
        self.f.start('come', 0)
        self.f.update(person(0, .1), reading(1.0, .1), .1)               # driving
        self.f.update(person(0, .15), reading(1.0, .15), .15, front_edge=True)
        m = self.f.update(person(0, .2), reading(1.0, .2), .2)           # sensor already clear again
        self.assertTrue(m.left < 0 and m.right < 0)                      # ...but it backs off
        self.assertEqual(self.f.stay, 'edge')                            # and never drives forward again
        t = 2.0
        m = self.f.update(person(0, t), reading(1.0, t), t)
        self.assertFalse(m.left > 0 and m.right > 0)

    def test_front_edge_reverses_on_the_same_tick(self):
        # 2026-12-01: waiting one tick (~0.1 s) before reversing let it tip over the lip
        self.f.start('come', 0)
        self.f.update(person(0, .1), reading(1.0, .1), .1)                # driving
        m = self.f.update(person(0, .15), reading(1.0, .15), .15, front_edge=True)
        self.assertTrue(m.left < 0 and m.right < 0)
        self.assertAlmostEqual(-m.left, EDGE_BACKOFF_POWER)               # backs off at the edge power

    def test_turns_in_place_use_turn_power(self):
        self.f.start('follow', 0)
        m = self.f.update(person(-0.95, .1), reading(.9, .1), .1)         # far off: pivot
        self.assertEqual(m.left, -m.right)
        self.assertAlmostEqual(abs(m.left), max(self.c.follow_speed, TURN_POWER))

    def test_aims_first_then_drives_straight(self):
        # 2026-12-01: curving from 0.5 off-centre drove an S (overshot to the other side). Now it turns
        # in place to face them first, then drives straight: the diagonal, not an S.
        self.f.start('follow', 0)
        m = self.f.update(person(AIM_X + 0.1, 0.1), reading(0.9, 0.1), 0.1)
        self.assertEqual(m.left, -m.right)                 # pivot to aim
        self.assertGreater(m.left, 0)                      # ...to the right
        m = self.settle(self.f, 0.05, 1.0, 2.0)            # now nearly centred
        self.assertEqual(m.left, m.right)                  # dead straight
        self.assertGreater(m.left, 0)

    def test_no_steering_left_over_from_an_earlier_drive(self):
        # 2026-12-01: a learned bias from a drive with the person off to the left kept it turning left
        # on the next drive with them centred -> S-curve
        self.f.start('follow', 0)
        self.settle(self.f, -0.2, 0.1, 3.0)
        self.f.start('follow', 4)
        m = self.settle(self.f, -0.05, 4.1, 5.0)
        self.assertEqual(m.left, m.right)

    def test_steering_eases_in_like_a_lane_merge(self):
        # 2026-12-01: full steering on the first frame swerved; now it builds up at STEER_RATE per second
        self.f.start('follow', 0)
        first = self.f.update(person(-0.2, 0.1), reading(0.9, 0.1), 0.1)
        self.assertEqual(first.left, first.right)          # starts straight
        prev = 0.0
        for i in range(2, 12):
            t = i / 10
            self.f.update(person(-0.2, t), reading(0.9, t), t)
            self.assertLessEqual(abs(self.f.steer - prev), STEER_RATE * 0.1 + 1e-9)
            prev = self.f.steer
        self.assertLess(self.f.steer, 0)                   # ...and does end up curving left

    def test_curves_harder_and_slows_when_off_centre(self):
        self.f.start('follow', 0)
        centred = self.f.update(person(0.0, 0.1), reading(0.9, 0.1), 0.1)
        self.assertEqual(centred.left, centred.right)
        off = self.settle(self.f, 0.3, 0.2, 1.5)
        self.assertGreater(off.left, 0)
        self.assertLess(off.right, 0.9 * off.left)          # person right: curves right (gently)
        self.assertGreater(off.right, 0.4 * off.left)       # ...but the inner wheel keeps turning
        # (2026-11-30: a nearly stopped inner wheel stalled on the power bank and the robot zigzagged)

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

    def test_retreat_backs_away_until_far_edge_or_timeout(self):
        c = Config(retreat_distance_m=0.75, retreat_max_seconds=4.0)
        f = Follower(c)
        f.start('retreat', 0)
        m = f.update(person(t=0.1), reading(0.3, 0.1), 0.1)
        self.assertTrue(m.left < 0 and m.right < 0)               # backing straight away
        self.assertNotEqual(f.update(person(t=.2), reading(0.8, 0.2), 0.2), STOP)   # one far echo: keep going
        self.assertEqual(f.update(person(t=.3), reading(0.8, 0.3), 0.3), STOP)      # two in a row: done
        self.assertFalse(f.active)
        f.start('retreat', 1)
        self.assertEqual(f.update(person(t=1.1), reading(0.3, 1.1), 1.1, back_edge=True), STOP)   # desk edge
        self.assertFalse(f.active)
        f.start('retreat', 2)
        f.update(person(t=2.1), reading(0.3, 2.1), 2.1)
        self.assertEqual(f.update(person(t=6.1), reading(0.3, 6.1), 6.1), STOP)    # never far enough: time cap
        self.assertEqual(f.drain_events()[-1][0], 'retreated')

    def test_face_mission_turns_on_fresh_sightings_until_centred(self):
        self.f.start('face', 0)
        m = self.f.update(person(0.6, 0.1), reading(0.4, 0.1), 0.1)
        self.assertTrue(m.left > 0 > m.right)                     # person right: turn right, in place
        held = Person(True, 0.6, 1.0, True, False, 0.1, 'person', False)
        self.assertEqual(self.f.update(held, reading(0.4, 1.0), 1.0), STOP)   # held box: no turn
        self.assertEqual(self.f.update(person(0.05, 1.5), reading(0.4, 1.5), 1.5), STOP)
        self.assertFalse(self.f.active)                           # centred: done
        self.assertEqual(self.f.drain_events()[-1], ('faced', 'Facing you.'))
        self.f.start('face', 2)
        self.f.update(person(t=2.1, detected=False), reading(0.4, 2.1), 2.1)
        self.assertEqual(self.f.update(person(t=10.5, detected=False), reading(0.4, 10.5), 10.5), STOP)
        self.assertFalse(self.f.active)                           # nobody: gives up

    def test_turns_lengthen_after_a_stall_and_shorten_after_an_overshoot(self):
        self.f.start('face', 0)
        first = self.f.update(person(0.6, 0.1), reading(0.4, 0.1), 0.1)
        first_len = self.f.pulse_until - 0.1
        self.assertTrue(first.left > 0 > first.right)
        self.f.update(person(0.6, 2.0), reading(0.4, 2.0), 2.0)      # didn't move: stalled
        self.assertAlmostEqual(self.f.turn_boost, 1.4)
        self.assertGreater(self.f.pulse_until - 2.0, first_len)       # so the next turn is longer
        self.f.update(person(-0.5, 4.0), reading(0.4, 4.0), 4.0)     # swung past the centre
        self.assertAlmostEqual(self.f.turn_boost, 1.4 * 0.7)
        for t in range(6, 40, 2):                                     # never beyond the cap
            self.f.update(person(-0.5, t), reading(0.4, t), t)
        self.assertLessEqual(self.f.turn_boost, 2.5)

    def test_come_uses_the_distance_sensor_when_the_camera_misses_the_user(self):
        self.f.start('come', 0)
        m = self.f.update(person(t=0.1, detected=False), reading(0.8, 0.1), 0.1)
        self.assertTrue(m.left > 0 and m.right > 0)               # something 0.8 m ahead: drive to it
        self.assertTrue(self.f.approached)
        self.assertEqual(self.f.update(person(t=2, detected=False), reading(0.28, 2), 2), STOP)
        self.assertFalse(self.f.active)                           # at the stop distance: arrived
        self.assertEqual(self.f.drain_events()[-1][0], 'reached')
        far = Follower(self.c); far.start('come', 0)
        self.assertEqual(far.update(person(t=0.1, detected=False), reading(1.6, 0.1), 0.1), STOP)  # too far: look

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
        first = self.f.update(person(0, .2), reading(1.0, .2), .2, front_edge=True)
        self.assertTrue(first.left < 0 and first.right < 0)  # reverses on the same tick (2026-12-01)
        back = self.f.update(person(0, .21), reading(1.0, .21), .21, front_edge=True)
        self.assertTrue(back.left < 0 and back.right < 0)
        self.assertEqual(self.f.stay, 'edge')
        t = 2.0   # after the back-off and settle
        m = self.f.update(person(0.0, t), reading(1.0, t), t)
        self.assertEqual(m, STOP)                         # centred: stays, does not drive again
        m = self.f.update(person(0.8, t + .1), reading(1.0, t + .1), t + .1)
        self.assertEqual(m.left, -m.right)                # off to the side: turn to face only

    def test_new_range_stops_drive_without_a_new_camera_frame(self):
        self.f.start('come', 0)
        seen = person(0, .1)
        self.assertNotEqual(self.f.update(seen, reading(.9, .1), .1), STOP)
        self.assertEqual(self.f.update(seen, reading(.2, .12), .12), STOP)
        self.assertFalse(self.f.active)

    def test_back_edge_while_backing_away_moves_forward_off_it(self):
        # 2026-12-01: a back edge gets the same reaction as a front edge, mirrored
        self.f.start('retreat', 0)
        m = self.f.update(person(0, .1), reading(.4, .1), .1)
        self.assertTrue(m.left < 0 and m.right < 0)                       # backing away
        m = self.f.update(person(0, .2), reading(.4, .2), .2, back_edge=True)
        self.assertAlmostEqual(m.left, EDGE_BACKOFF_POWER)                # forward off it, same tick
        self.assertAlmostEqual(m.right, EDGE_BACKOFF_POWER)
        m = self.f.update(person(0, .5), reading(.4, .5), .5)              # sensor clear: keeps going
        self.assertGreater(m.left, 0)
        t = 2.0
        self.assertEqual(self.f.update(person(0, t), reading(.4, t), t), STOP)   # then done, no more backing
        self.assertFalse(self.f.active)

    def test_front_edge_reverses_until_a_back_edge_then_stops(self):
        self.f.start('come', 0)
        self.f.update(person(0, .1), reading(1.0, .1), .1)                            # driving
        m = self.f.update(person(0, .15), reading(1.0, .15), .15, front_edge=True)
        self.assertTrue(m.left < 0 and m.right < 0)                                   # reversing
        m = self.f.update(person(0, .6), reading(1.0, .6), .6)
        self.assertTrue(m.left < 0 and m.right < 0)                                   # still reversing
        m = self.f.update(person(0, .7), reading(1.0, .7), .7, back_edge=True)
        self.assertEqual(m, STOP)                     # reached the back edge: stop (no bounce forward)

    def test_back_edge_forward_move_lasts_half_a_second(self):
        self.f.start('retreat', 0)
        self.f.update(person(0, .1), reading(.4, .1), .1)
        self.f.update(person(0, .2), reading(.4, .2), .2, back_edge=True)
        self.assertGreater(self.f.update(person(0, .65), reading(.4, .65), .65).left, 0)   # 0.45 s in: moving
        self.assertEqual(self.f.update(person(0, .75), reading(.4, .75), .75), STOP)       # 0.55 s: done

    def test_back_edge_move_off_never_drives_into_the_user(self):
        self.f.start('retreat', 0)
        self.f.update(person(0, .1), reading(.4, .1), .1)
        self.f.update(person(0, .2), reading(.4, .2), .2, back_edge=True)
        self.assertEqual(self.f.update(person(0, .3), reading(.1, .3), .3), STOP)   # user right there

    def test_edge_cancels_turn_and_reverse_pulses(self):
        self.f.start('follow', 0)
        self.assertNotEqual(self.f.update(person(.8, .1), reading(1, .1), .1), STOP)
        first = self.f.update(person(.8, .11), reading(1, .11), .11, front_edge=True)
        self.assertTrue(first.left < 0 and first.right < 0)  # cancels the turn and reverses at once
        reverse = self.f.update(person(0, .12), reading(1, .12), .12, front_edge=True)
        self.assertLess(reverse.left, 0)
        self.assertEqual(self.f.update(person(0, .13), reading(1, .13), .13, back_edge=True), STOP)

    def test_new_distance_stops_blind_forward_pulse(self):
        self.f.start('come', 0)
        unseen = person(t=.1, detected=False)
        self.assertNotEqual(self.f.update(unseen, reading(.8, .1), .1), STOP)
        self.assertEqual(self.f.update(unseen, reading(.2, .11), .11), STOP)

    def test_sensor_fault_interrupts_pulse(self):
        for bad_camera in (False, True):
            with self.subTest(camera=bad_camera):
                f = Follower(self.c)
                f.start('follow', 0)
                f.update(person(.8, .1), reading(1, .1), .1)
                camera = Person(valid=False) if bad_camera else person(.8, .11)
                sonar = reading(1, .11) if bad_camera else SensorReading(valid=False)
                self.assertEqual(f.update(camera, sonar, .11), STOP)

    def test_wiggle_and_turn_invert(self):
        self.f.start('wiggle', 0)
        first = self.f.update(person(), reading(1), 0)
        self.assertTrue(first.left < 0 < first.right)
        inverted = Follower(Config(turn_invert=True))
        inverted.start('follow', 0)
        m = self.settle(inverted, -0.2, .1, 1.1)
        self.assertGreater(m.left, m.right)

    def test_wiggle_stops_on_any_edge(self):
        for edge in ({'front_edge': True}, {'back_edge': True}):
            self.f.start('wiggle', 0)
            self.assertEqual(self.f.update(person(), reading(1), 0, **edge), STOP)
            self.assertFalse(self.f.active)

    def test_placed_forgets_the_desk_edge_and_drives_again(self):
        self.f.start('come', 0)
        self.f.update(person(0, .1), reading(1.0, .1), .1)
        self.f.update(person(0, .2), reading(1.0, .2), .2, front_edge=True)   # stops at once...
        self.f.update(person(0, .25), reading(1.0, .25), .25, front_edge=True)  # ...then backs off
        self.assertEqual(self.f.stay, 'edge')                 # would only face from now on
        self.f.placed(3.0)                                    # picked up, put down further away
        self.assertIsNone(self.f.stay)
        self.assertFalse(self.f.near_edge(3.0))
        m = self.f.update(person(0, 3.1), reading(1.0, 3.1), 3.1)
        self.assertTrue(m.left > 0 and m.right > 0)           # drives over again

    def test_warns_when_turns_never_move_the_image(self):
        self.f.start('face', 0)
        self.f.turn_from_x = None
        for _ in range(DEAD_TURNS_WARN):
            self.f.turn_from_x = -0.45
            self.f._learn_turn(-0.45)                         # turned, but the person didn't move
        self.assertIn('no_power', [kind for kind, _ in self.f.drain_events()])
        self.f.turn_from_x = -0.45
        self.f._learn_turn(-0.10)                             # it moved: counter resets
        self.assertEqual(self.f.dead_turns, 0)

    def test_near_edge_after_front_edge(self):
        self.assertFalse(self.f.near_edge(0))
        self.f.start('come', 0)
        self.f.update(person(0, .1), reading(1.0, .1), .1)
        self.f.update(person(0, .2), reading(1.0, .2), .2, front_edge=True)   # stops at once...
        self.f.update(person(0, .25), reading(1.0, .25), .25, front_edge=True)  # ...then backs off
        self.assertTrue(self.f.near_edge(.3))             # backing off
        self.f.stop('done')
        self.f.stay = None
        self.f.status = 'done'
        self.assertTrue(self.f.near_edge(5))              # still inside the guard window
        self.assertFalse(self.f.near_edge(20))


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

    def test_lift_rearms_after_being_put_back_down(self):
        # 2026-12-01: a latched 'lifted' fault froze the robot after every pick-up until a manual reset
        c, motors, sensors, safety = self.make(auto_rearm=True)     # as in config.deskbuddy.json
        safety.check(); time.sleep(.02)
        self.assertTrue(safety.reset())
        sensors.edges.update(front_left=True, rear_left=True)        # picked up
        self.assertFalse(safety.check())
        self.assertIn('lifted', safety.reason)
        self.assertFalse(safety.latched)
        sensors.edges.update(front_left=False, rear_left=False)      # back on the table
        safety.check(); time.sleep(.02); safety.check()
        self.assertEqual(safety.reason, '')                          # re-armed by itself
        self.assertFalse(motors.inhibited)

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

    def test_directional_gpio_callback_brakes_without_other_sensor_reads(self):
        c, motors, sensors, safety = self.make()
        motors.arm(time.monotonic() - .1)
        motors.command(Motion(.5, .5), time.monotonic())
        self.assertGreater(motors.output.left, 0)
        sensors.edges['front_left'] = True
        with patch.object(safety.camera, 'snapshot', side_effect=AssertionError('camera lock')), \
                patch.object(safety.ranges, 'snapshot', side_effect=AssertionError('range lock')):
            safety.on_edge()
        self.assertEqual(motors.output, STOP)
        self.assertTrue(motors.front_edge)
        self.assertFalse(motors.inhibited)  # directional escape remains available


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
        a.follower.start('come', time.monotonic())     # follow only drives during a study-session mission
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

    def test_follow_is_for_study_sessions_come_at_break_back_away_at_next_round(self):
        a = self.app
        self.assertTrue(a.safety.reset())                          # startup safety stop turns follow off
        a.config.focus_repeats = 2
        a.follow = True
        started = []
        original_start = a.follower.start
        a.follower.start = lambda mission, now: (started.append(mission), original_start(mission, now))
        self.tick_for(.05)
        self.assertIsNone(a.follower.mission)                     # idle: no following around
        a.companion.interact('focus', time.monotonic())
        self.tick_for(.45)                                         # focus .2 s -> celebration -> break
        self.assertEqual(a.companion.state, State.BREAK)
        self.assertIn('come', started)                             # break: comes over
        a.came_over = True                                         # (it reached the user)
        a.follower.stop('reached')
        a.companion.timer.start(0.01, time.monotonic())
        self.tick_for(.1)
        self.assertTrue(a.companion.focus_pending)                 # break over: waits for a tap
        self.assertEqual(a.companion.state, State.BREAK)
        a.handle_taps([1], time.monotonic())                       # single tap: nothing starts
        self.tick_for(.03)
        self.assertEqual(a.companion.state, State.BREAK)
        a.handle_taps([2], time.monotonic())                       # double tap: next round
        self.tick_for(.03)
        self.assertEqual((a.companion.state, a.companion.cycle), (State.FOCUS, 2))
        self.assertEqual(started[-1], 'retreat')                   # ...and it backs out of the way
        self.assertNotIn('follow', started)

    def test_face_person_button_starts_a_face_turn_without_cooldown(self):
        a = self.app
        self.assertTrue(a.safety.reset())
        self.assertTrue(a.face_person('operator', time.monotonic(), explicit=True))
        self.assertEqual(a.follower.mission, 'face')
        a.follower.stop('test')
        self.assertTrue(a.face_person('operator', time.monotonic(), explicit=True))   # pressed again: ok
        a.follower.start('come', time.monotonic())
        self.assertFalse(a.face_person('operator', time.monotonic(), explicit=True))  # busy with a break move

    def test_follow_on_from_first_focus_until_the_user_turns_it_off(self):
        a = self.app
        self.assertTrue(a.safety.reset())
        a.config.focus_repeats = 2
        a.follow = False
        a.companion.interact('focus', time.monotonic())
        self.tick_for(.03)
        self.assertTrue(a.follow)                                  # on by default for the session
        a.follow, a.follow_choice = False, False                   # user turns it off (button)
        self.tick_for(.45)                                         # focus -> celebration -> waiting break
        a.companion.acknowledge(time.monotonic())
        a.companion.timer.start(.01, time.monotonic())
        self.tick_for(.05)
        a.companion.start_next_round(time.monotonic())             # round 2 of the same session
        self.tick_for(.03)
        self.assertFalse(a.follow)                                 # stays off for this session
        a.companion.transition(State.IDLE, time.monotonic())
        self.tick_for(.03)
        a.companion.interact('focus', time.monotonic())            # a new session
        self.tick_for(.03)
        self.assertFalse(a.follow)                                 # ...and later ones: the user said off
        a.follow, a.follow_choice = True, True                     # user turns it back on
        a.companion.transition(State.IDLE, time.monotonic())
        self.tick_for(.03)
        a.companion.interact('focus', time.monotonic())
        self.tick_for(.03)
        self.assertTrue(a.follow)

    def test_back_away_after_any_approach_during_the_break(self):
        a = self.app
        self.assertTrue(a.safety.reset())
        a.follow = True
        a.follower.start('come', time.monotonic())
        a.follower.approached = True                               # drove toward the user
        self.tick_for(.03)
        self.assertTrue(a.came_over)

    def test_only_the_follow_button_changes_the_follow_setting(self):
        a = self.app
        self.assertTrue(a.safety.reset())
        a.follow = True
        a.follower.start('come', time.monotonic())
        a.drive('stop', time.monotonic())                          # website stop / tab switch
        self.assertTrue(a.follow)
        self.assertFalse(a.follower.active)                        # ...the current move does stop
        a.drive('up', time.monotonic())                            # hand-driving
        self.assertTrue(a.follow)
        a.handle('space', time.monotonic())                        # emergency stop
        self.assertTrue(a.follow)
        a.handle('a', time.monotonic())                            # the Follow button
        self.assertFalse(a.follow)

    def _focus_ready(self):
        a = self.app
        self.assertTrue(a.safety.reset())
        a.companion.interact('focus', time.monotonic())
        self.tick_for(.03)
        return a

    def test_phone_check_in_uses_follow_moves_then_backs_away(self):
        a = self._focus_ready()
        a.phone_coach.enabled = a.phone_coach.allow_approach = True
        a.phone_coach.focusing = True
        a._phone_checkin_moves(Motion(.3, .3), time.monotonic())     # coach asks for a check-in
        self.assertEqual((a.follower.mission, a.phone_checkin, a.checkin_kind), ('come', True, 'phone'))
        a.came_over = True                                           # it drove over to the user
        a.follower.stop('reached')
        a._phone_checkin_moves(STOP, time.monotonic())
        self.assertIsNotNone(a.checkin_back_at)                      # stays a moment...
        a.checkin_back_at = time.monotonic()
        a._phone_checkin_moves(STOP, time.monotonic())
        self.assertEqual(a.follower.mission, 'retreat')              # ...then backs away
        self.assertFalse(a.phone_checkin)

    def test_coach_turns_use_the_follow_face_move(self):
        a = self._focus_ready()
        a._phone_checkin_moves(Motion(.3, -.3), time.monotonic())
        self.assertEqual(a.follower.mission, 'face')

    def test_tap_during_a_phone_check_in_backs_it_away(self):
        a = self._focus_ready()
        a.phone_coach.enabled = a.phone_coach.focusing = True
        self.assertTrue(a.start_checkin('phone', time.monotonic()))
        self.assertEqual(a.follower.mission, 'come')
        a.came_over = True
        a.follower.stop('reached')
        a._phone_checkin_moves(STOP, time.monotonic())
        started = []
        original_start = a.follower.start
        a.follower.start = lambda mission, now: (started.append(mission), original_start(mission, now))
        a.handle_taps([1], time.monotonic())                         # 'I'm locking in'
        self.tick_for(.03)
        self.assertEqual(started, ['retreat'])                       # backs away (may finish at once: 0.9 m)

    def test_double_tap_interrupts_an_ongoing_phone_approach_immediately(self):
        a = self._focus_ready()
        a.phone_coach.enabled = a.phone_coach.focusing = True
        now = time.monotonic()
        a.start_checkin('phone', now)
        a.follower.approached = True
        a.handle_taps([2], now)
        self.assertEqual(a.motors.output, STOP)
        self.assertEqual(a.follower.mission, 'retreat')
        self.assertFalse(a.phone_checkin)
        self.assertEqual(a.phone_coach.ack_until, now+20)
        self.assertEqual(a.phone_coach.snooze_until, 0)

    def test_phone_clear_event_returns_without_waiting_for_approach_to_finish(self):
        a = self._focus_ready()
        a.phone_coach.enabled = a.phone_coach.focusing = True
        now = time.monotonic()
        a.start_checkin('phone', now)
        a.follower.approached = True
        a.phone_coach.return_requested = True
        a._phone_checkin_moves(STOP, now)
        self.assertEqual(a.follower.mission, 'retreat')
        self.assertFalse(a.phone_checkin)

    def test_off_center_followup_starts_a_full_approach_not_just_a_face_turn(self):
        a = self._focus_ready()
        a.phone_coach.enabled = a.phone_coach.focusing = a.phone_coach.allow_approach = True
        now = time.monotonic()
        a.phone_coach.approach_until = now+2
        a._phone_checkin_moves(Motion(.3,-.3), now)
        self.assertEqual(a.follower.mission, 'come')
        self.assertTrue(a.phone_checkin)

    def test_desk_edge_stops_a_check_in_without_backing_up(self):
        a = self._focus_ready()
        a.phone_coach.enabled = a.phone_coach.focusing = True
        a.start_checkin('phone', time.monotonic())
        a.came_over = True
        a.motors.front_edge = True
        a._phone_checkin_moves(STOP, time.monotonic())
        self.assertFalse(a.follower.active)
        self.assertFalse(a.phone_checkin)

    def test_tap_starts_the_waiting_break(self):
        a = self.app
        a.companion.interact('focus', time.monotonic())
        self.tick_for(.45)
        self.assertEqual((a.companion.state, a.companion.break_pending), (State.BREAK, True))
        self.assertIsNone(a.companion.timer.deadline)              # not counting down yet
        a.sensors.set(taps=2)                                      # double tap
        self.tick_for(.03)
        self.assertFalse(a.companion.break_pending)
        self.assertGreater(a.companion.timer.remaining(time.monotonic()), 4)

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

    def test_break_approach_preempts_face_turn(self):
        a = self.app
        a.follow = True
        a.companion.transition(State.CELEBRATION, time.monotonic())
        a.follower_seen_state = State.CELEBRATION
        a.follower.start('face', time.monotonic())
        a.companion.transition(State.BREAK, time.monotonic())
        a._update_follower_mission(State.CELEBRATION, time.monotonic(), True)
        self.assertEqual(a.follower.mission, 'come')

    def test_old_phone_checkin_cannot_cancel_break_approach(self):
        a = self.app
        a.follow = True
        a.follower_seen_state = State.FOCUS
        a.phone_checkin = True
        a.companion.transition(State.BREAK, time.monotonic())
        a._update_follower_mission(State.FOCUS, time.monotonic(), True)
        a._phone_checkin_moves(STOP, time.monotonic())
        self.assertFalse(a.phone_checkin)
        self.assertEqual(a.follower.mission, 'come')

    def test_break_double_tap_keeps_the_robot_there_until_focus_starts(self):
        # 2026-12-01: the robot stays by the user for the whole break and backs away when focus starts
        a = self.app
        a.follow = True
        a.config.focus_repeats = 2
        a.companion.interact('focus', time.monotonic())
        a.companion.update(True, a.companion.timer.deadline)
        a.companion.update(True, a.companion.entered + a.config.celebration_seconds + .001)
        self.assertEqual(a.companion.state, State.BREAK)
        a.follower_seen_state = State.BREAK
        a.follower.start('come', time.monotonic())
        a.follower.approached = a.came_over = True
        a.handle_taps([2], time.monotonic())                    # double tap: break timer starts...
        self.assertFalse(a.companion.break_pending)
        self.assertNotEqual(a.follower.mission, 'retreat')      # ...but it stays by the user
        a._update_follower_mission(State.BREAK, time.monotonic(), True)
        self.assertNotEqual(a.follower.mission, 'retreat')
        a.companion.update(True, a.companion.timer.deadline)    # break over: next round waits
        self.assertEqual((a.companion.state, a.companion.focus_pending), (State.BREAK, True))
        a._update_follower_mission(State.BREAK, time.monotonic(), True)
        self.assertNotEqual(a.follower.mission, 'retreat')      # still there while waiting
        a.handle_taps([2], time.monotonic())                    # double tap: next focus round
        a._update_follower_mission(State.BREAK, time.monotonic(), True)
        self.assertEqual(a.companion.state, State.FOCUS)
        self.assertEqual(a.follower.mission, 'retreat')         # now it backs out of the way

    def test_automatic_break_expiry_reverses_without_a_tap(self):
        a = self.app
        a.config.auto_advance_breaks = True
        a.config.focus_repeats = 2
        a.follow = True
        now = time.monotonic()
        a.companion.interact('focus', now)
        a.companion.update(True, a.companion.timer.deadline)
        a.companion.update(True, a.companion.entered + a.config.celebration_seconds + .001)
        a.follower_seen_state = State.BREAK
        a.follower.start('come', now)
        a.follower.approached = a.came_over = True
        a.companion.update(True, a.companion.timer.deadline)
        a._update_follower_mission(State.BREAK, time.monotonic(), True)
        self.assertEqual(a.companion.state, State.FOCUS)
        self.assertEqual(a.follower.mission, 'retreat')

    def test_break_ack_before_the_robot_arrives_lets_it_finish_coming_over(self):
        a = self.app
        a.follow = True
        a.companion._break_after_focus = True
        a.companion.transition(State.BREAK, time.monotonic())
        a.follower.start('come', time.monotonic())
        a.handle_taps([2], time.monotonic())                    # double tap before it got there
        self.assertFalse(a.companion.break_pending)
        self.assertEqual(a.follower.mission, 'come')            # keeps coming to stay for the break

    def test_put_back_down_faces_the_user_again(self):
        a = self.app
        self.assertTrue(a.safety.reset())
        a.companion.state = State.IDLE                        # awake (it sleeps at start-up)
        a.came_over = True
        t = time.monotonic()
        a.motors.front_edge = a.motors.back_edge = True       # picked up
        a._check_placed(t)
        a._check_placed(t + .2)
        a.motors.front_edge = a.motors.back_edge = False      # bump-length lifts are ignored...
        a._check_placed(t + .3)
        self.assertIsNone(a.lifted_since)
        a.motors.front_edge = a.motors.back_edge = True       # ...a real lift is not
        a._check_placed(t + 1)
        a._check_placed(t + 2)
        a.motors.front_edge = a.motors.back_edge = False      # put down somewhere else
        a._check_placed(t + 2.1)
        self.assertNotEqual(a.follower.mission, 'face')       # waits until it has been let go
        a._check_placed(t + 3.2)
        self.assertEqual(a.follower.mission, 'face')
        self.assertFalse(a.came_over)                         # nothing to back away from now

    def test_put_back_down_during_come_drives_over_again(self):
        a = self.app
        self.assertTrue(a.safety.reset())
        a.companion.state = State.IDLE
        a.follower.start('come', time.monotonic())
        a.follower.stay = 'edge'
        t = time.monotonic()
        a.motors.front_edge = a.motors.back_edge = True
        a._check_placed(t)
        a.motors.front_edge = a.motors.back_edge = False
        a._check_placed(t + 1)
        a._check_placed(t + 2.1)
        self.assertEqual(a.follower.mission, 'come')
        self.assertIsNone(a.follower.stay)

    def test_no_celebration_wiggle_at_desk_edge(self):
        # 2026-11-30: a wiggle right after a front edge cancelled the back-off and spun it off the desk
        a = self.app
        self.assertTrue(a.safety.reset())
        a.follow = True
        a.companion.interact('focus', time.monotonic())
        a.follower.edge_times = [time.monotonic()]       # just backed off a desk edge
        self.tick_for(.25)
        self.assertEqual(a.companion.state, State.CELEBRATION)
        self.assertNotEqual(a.follower.mission, 'wiggle')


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
        if c.kick_seconds > 0:
            self.assertEqual((in1.value, in3.value), (1.0, c.right_trim))   # kick: full (trimmed) power
        else:   # robot profile: no kick on the AA pack (it jerked) -> straight to the asked power
            self.assertAlmostEqual(in1.value, .5)
            self.assertAlmostEqual(in3.value, .5 * c.right_trim)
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
        kick = 1.0 if c.kick_seconds > 0 else .5
        self.assertEqual((in1.value, in2.value), (0, kick))
        self.assertEqual(in3.value, kick)                          # turning in place: untrimmed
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
