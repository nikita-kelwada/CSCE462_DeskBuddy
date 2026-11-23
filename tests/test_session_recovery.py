from pathlib import Path
import tempfile
import time
import unittest

from config import Config
from web_app import Dashboard


class RecoveryTests(unittest.TestCase):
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
