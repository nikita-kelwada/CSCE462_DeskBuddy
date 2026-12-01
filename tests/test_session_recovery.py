from pathlib import Path
import tempfile
import time
import unittest

from deskbuddy.config import Config
from deskbuddy.web_app import Dashboard


class RecoveryTests(unittest.TestCase):
    def test_automatic_break_snapshot_and_recovery_preserve_elapsed_time(self):
        from deskbuddy.behaviors import State
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / 'automatic-break.sqlite3'
            first = Dashboard(Config(auto_advance_breaks=True, focus_seconds=30, break_seconds=5), path)
            try:
                pet = first.app.companion
                pet._break_after_focus = True
                pet.transition(State.BREAK, time.monotonic() - 2)
                state = first.snapshot()
                self.assertTrue(state['break_pending'])
                self.assertTrue(state['break_running'])
                self.assertAlmostEqual(state['remaining'], 3, delta=.2)
            finally:
                first.close()
            second = Dashboard(Config(auto_advance_breaks=True), path)
            try:
                state = second.snapshot()
                self.assertTrue(state['paused'])
                self.assertAlmostEqual(state['remaining'], 3, delta=.2)
            finally:
                second.close()

    def test_repeated_plan_recovers_round_and_frozen_lengths(self):
        from deskbuddy.behaviors import State
        with tempfile.TemporaryDirectory() as temp:
            path=Path(temp)/'plan.sqlite3'
            first=Dashboard(Config(focus_seconds=30,break_seconds=5,focus_repeats=3),path)
            first.command('/api/timer',{'action':'start'})
            pet=first.app.companion
            # Advance through one focus, celebration and break without waiting in real time.
            end=pet.timer.deadline
            pet.update(True,end);pet.update(True,end+first.app.config.celebration_seconds)
            pet.acknowledge(end+first.app.config.celebration_seconds)   # tap: break starts
            pet.update(True,pet.timer.deadline)
            self.assertTrue(pet.focus_pending)          # next round waits for the user's tap
            pet.start_next_round(time.monotonic())
            first.session_seconds=30
            self.assertEqual((pet.state,pet.cycle),(State.FOCUS,2))
            pet.timer.start(29,time.monotonic())
            pet.timer.total_seconds=30
            first.command('/api/settings',{'focus_seconds':60,'break_seconds':10,'focus_repeats':4})
            first.close()
            second=Dashboard(Config(),path)
            try:
                pet=second.app.companion
                self.assertEqual((pet.cycle,pet.cycles),(2,3))
                self.assertEqual((pet.cycle_focus_seconds,pet.cycle_break_seconds),(30,5))
                self.assertTrue(second.snapshot()['paused'])
                self.assertEqual(second.snapshot()['focus_seconds'],60)
                self.assertEqual(second.snapshot()['focus_repeats'],4)
            finally:second.close()

    def test_restart_during_celebration_recovers_upcoming_break_paused(self):
        from deskbuddy.behaviors import State
        with tempfile.TemporaryDirectory() as temp:
            path=Path(temp)/'plan.sqlite3'
            first=Dashboard(Config(focus_seconds=30,break_seconds=5,focus_repeats=2),path)
            first.command('/api/timer',{'action':'start'})
            pet=first.app.companion
            pet.update(True,pet.timer.deadline)
            self.assertEqual(pet.state,State.CELEBRATION)
            first.close()
            second=Dashboard(Config(),path)
            try:
                s=second.snapshot()
                self.assertEqual((s['state'],s['cycle'],s['cycles']),('break',1,2))
                self.assertTrue(s['paused'])
                self.assertEqual(s['remaining'],5)
                self.assertFalse(s['alert'])
            finally:second.close()

    def test_running_session_recovers_paused_without_counting_downtime(self):
        with tempfile.TemporaryDirectory() as temp:
            path=Path(temp)/'sessions.sqlite3'
            first=Dashboard(Config(focus_seconds=120),path)
            first.command('/api/tasks',{'title':'Prepare robot demo'})
            task=first.snapshot()['tasks'][0]['id']
            first.command('/api/tasks',{'action':'select','id':task})
            first.command('/api/timer',{'action':'start'})
            remaining=first.snapshot()['remaining']
            first.close()
            second=Dashboard(Config(),path)
            try:
                state=second.snapshot()
                self.assertEqual(state['state'],'focus')
                self.assertTrue(state['paused'])
                self.assertTrue(state['robot']['inhibited'])
                self.assertEqual(state['active_task'],task)
                self.assertEqual(state['timer_seconds'],120)
                self.assertAlmostEqual(state['remaining'],remaining,delta=.1)
                self.assertEqual(state['sessions'],[])
                self.assertEqual(second.session_task,'Prepare robot demo')
                held=state['remaining']
                time.sleep(.02)
                self.assertEqual(second.snapshot()['remaining'],held)
                second.command('/api/timer',{'action':'reset'})
            finally:
                second.close()
            third=Dashboard(Config(),path)
            try:
                self.assertNotEqual(third.snapshot()['state'],'focus')
            finally:
                third.close()

    def test_corrupt_saved_timer_is_discarded(self):
        with tempfile.TemporaryDirectory() as temp:
            path=Path(temp)/'sessions.sqlite3'
            first=Dashboard(Config(),path)
            first.close()
            import sqlite3
            with sqlite3.connect(path) as db:
                db.execute('INSERT INTO runtime VALUES(1,?)',('{"state":"focus","remaining":999999999}',))
            with self.assertLogs(level='WARNING'):
                second=Dashboard(Config(),path)
            try:
                self.assertEqual(second.snapshot()['sessions'],[])
                self.assertTrue(second.snapshot()['robot']['inhibited'])
            finally:
                second.close()
