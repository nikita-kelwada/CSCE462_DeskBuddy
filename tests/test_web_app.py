import http.client
import json
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import Mock

from deskbuddy.config import Config
from deskbuddy.timer import Countdown
from deskbuddy.web_app import Dashboard, Handler, Server


class CountdownPauseTests(unittest.TestCase):
    def test_pause_resume_preserves_remaining_and_does_not_expire(self):
        timer = Countdown()
        timer.start(10, 100)
        timer.pause(104)
        self.assertEqual(timer.remaining(1000), 6)
        self.assertFalse(timer.expired(1000))
        timer.resume(1000)
        self.assertEqual(timer.remaining(1001), 5)
        self.assertTrue(timer.expired(1006))
        timer.cancel()
        self.assertIsNone(timer.paused_remaining)


class DashboardTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.database = Path(self.temp.name) / 'test.sqlite3'
        self.dashboard = Dashboard(Config(focus_seconds=1, break_seconds=10), self.database)
        self.server = Server(('127.0.0.1', 0), Handler)
        self.server.dashboard = self.dashboard
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.dashboard.start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()
        self.dashboard.close()
        self.temp.cleanup()

    def request(self, method, path, data=None, token=True, origin=None):
        if path == '/api/drive' and data is not None and 'epoch' not in data:
            data = {**data, 'epoch': self.dashboard.drive_epoch}
        conn = http.client.HTTPConnection('127.0.0.1', self.server.server_port, timeout=3)
        headers = {'Content-Type': 'application/json'}
        if token:
            headers['X-Control-Token'] = self.dashboard.token
        if origin:
            headers['Origin'] = origin
        conn.request(method, path, body=json.dumps(data) if data is not None else None, headers=headers)
        res = conn.getresponse()
        raw = res.read()
        result = json.loads(raw) if res.getheader('Content-Type') == 'application/json' else raw
        conn.close()
        return res.status, result

    def test_robot_audio_api_volume_persistence_and_output_status(self):
        self.assertFalse(self.dashboard.snapshot()['audio']['available'])
        self.assertEqual(self.request('POST', '/api/audio', {'action':'test'})[0], 400)
        self.assertEqual(self.request('POST', '/api/audio', {'action':'volume','volume':0.6}, token=False)[0], 403)
        for volume in (-0.1, 1.1, True, '50', None):
            self.assertEqual(self.request('POST', '/api/audio', {'action':'volume','volume':volume})[0], 400)
        for volume in (0, 0.6):
            code, result = self.request('POST', '/api/audio', {'action':'volume','volume':volume})
            self.assertEqual(code, 200)
            self.assertEqual(result['audio']['volume'], volume)
        restored = Dashboard(Config(), self.database)
        try:
            self.assertEqual(restored.app.audio.volume, 0.6)
        finally:
            restored.close()
        audio = self.dashboard.app.audio
        audio.pygame = Mock()
        audio.sounds['tap'] = Mock()
        code, result = self.request('POST', '/api/audio', {'action':'test'})
        self.assertEqual(code, 200)
        self.assertTrue(result['audio']['available'])
        audio.sounds['tap'].play.assert_called_once()
        self.assertTrue(result['robot']['inhibited'], 'sound test must not arm the motors')

    def test_frontend_and_request_protection(self):
        for path in ('/', '/app.js', '/style.css'):
            self.assertEqual(self.request('GET', path)[0], 200)
        self.assertEqual(self.request('POST', '/api/timer', {'action':'start'}, token=False)[0], 403)
        self.assertEqual(self.request('POST', '/api/timer', {'action':'start'}, origin='https://example.com')[0], 403)
        self.assertEqual(self.request('GET', '/../../config.py')[0], 404)
        self.assertEqual(self.request('GET', '/api/camera.jpg')[0], 503)   # live view: no frame in simulation
        self.assertEqual(self.request('POST', '/api/settings', {'focus_seconds':float('nan'), 'break_seconds':5})[0], 400)

    def test_tasks_and_settings_survive_restart(self):
        code, result = self.request('POST', '/api/tasks', {'title':'Build robot', 'project':'CSCE 462'})
        self.assertEqual(code, 200)
        task_id = result['tasks'][0]['id']
        self.request('POST', '/api/tasks', {'action':'select', 'id':task_id})
        self.request('POST', '/api/tasks', {'action':'toggle', 'id':task_id})
        self.assertEqual(self.request('POST', '/api/settings', {'focus_seconds':30,'break_seconds':5})[0], 200)
        for bad in (0, 101, 2.5, True, '3'):
            self.assertEqual(self.request('POST', '/api/settings',
                                          {'focus_seconds':30,'break_seconds':5,'focus_repeats':bad})[0], 400)
        self.assertEqual(self.request('POST', '/api/settings',
                                      {'focus_seconds':30,'break_seconds':5,'focus_repeats':3})[0], 200)
        self.assertEqual(self.request('POST', '/api/settings', {'focus_seconds':30,'break_seconds':5})[0], 200)
        other = Dashboard(Config(), self.database)
        try:
            state = other.snapshot()
            self.assertEqual(state['tasks'][0]['done'], 1)
            self.assertEqual(state['focus_seconds'], 30)
            self.assertEqual(state['focus_repeats'], 3)        # kept: presets don't send a repeat count
        finally:
            other.close()
        self.request('POST', '/api/tasks', {'action':'delete', 'id':task_id})
        state = self.dashboard.snapshot()
        self.assertEqual(state['tasks'], [])
        self.assertIsNone(state['active_task'])

    def test_completion_records_once_and_pause_does_not_complete(self):
        self.request('POST', '/api/tasks', {'title':'Focus task'})
        task_id = self.dashboard.snapshot()['tasks'][0]['id']
        self.request('POST', '/api/tasks', {'action':'select', 'id':task_id})
        self.request('POST', '/api/timer', {'action':'start'})
        self.assertEqual(self.request('POST', '/api/timer', {'action':'break'})[0], 400)
        self.request('POST', '/api/timer', {'action':'pause'})
        time.sleep(1.1)
        self.assertEqual(self.dashboard.snapshot()['sessions'], [])
        self.request('POST', '/api/timer', {'action':'resume'})
        until = time.monotonic() + 3
        while not self.dashboard.snapshot()['sessions'] and time.monotonic() < until:
            time.sleep(.03)
        state = self.dashboard.snapshot()
        self.assertIn(state['state'], ('celebration', 'break'))
        self.assertEqual(len(state['sessions']), 1)
        self.assertEqual(state['sessions'][0]['task_title'], 'Focus task')
        self.assertEqual(state['today']['sessions'], 1)
        self.assertEqual(state['today']['seconds'], 1)
        self.request('POST', '/api/timer', {'action':'reset'})
        self.assertEqual(len(self.dashboard.snapshot()['sessions']), 1)

    def test_timer_actions_keep_follow_and_robot_moves(self):
        app = self.dashboard.app
        app.follow = True
        app.follower.start('retreat', time.monotonic())
        self.request('POST', '/api/timer', {'action':'start'})      # starting focus revokes the phone lease
        self.assertTrue(app.follow)                                  # ...but must not turn Follow off
        self.assertIn(app.follower.mission, ('retreat', None))
        self.assertNotEqual(app.follower.status, 'Manual control')

    def test_motion_requires_reset_and_edge_latches(self):
        self.assertFalse(self.dashboard.snapshot()['robot']['moving'])
        self.request('POST', '/api/robot', {'action':'up'})
        time.sleep(.08)
        self.assertEqual(self.dashboard.snapshot()['robot']['left'], 0)
        time.sleep(.65)
        self.assertEqual(self.request('POST', '/api/robot', {'action':'reset'})[0], 200)
        self.request('POST', '/api/robot', {'action':'up'})
        time.sleep(.08)
        self.assertGreater(self.dashboard.snapshot()['robot']['left'], 0)
        self.assertTrue(self.dashboard.snapshot()['robot']['moving'])   # walking tag on the page
        self.request('POST', '/api/robot', {'action':'edge'})
        time.sleep(.05)
        state = self.dashboard.snapshot()['robot']
        self.assertTrue(state['inhibited'])
        self.assertEqual(state['left'], 0)
        self.assertTrue(state['moving'])                                  # stays on briefly after a stop
        self.assertEqual(self.request('POST', '/api/robot', {'action':'reset'})[0], 400)
        self.request('POST', '/api/robot', {'action':'edge'})
        time.sleep(.6)
        self.assertEqual(self.request('POST', '/api/robot', {'action':'reset'})[0], 200)
        self.request('POST', '/api/robot', {'action':'stop'})
        self.assertTrue(self.dashboard.snapshot()['robot']['inhibited'])

    def test_drive_sequence_release_and_hardware_policy(self):
        time.sleep(.65)
        self.request('POST', '/api/robot', {'action':'reset'})
        drive = {'client':'test-driver', 'sequence':1, 'direction':'up', 'speed':.15}
        self.assertEqual(self.request('POST', '/api/drive', drive)[0], 200)
        self.assertTrue(self.dashboard.snapshot()['robot']['manual_active'])
        self.request('POST', '/api/drive', {**drive, 'sequence':3, 'direction':'stop'})
        self.request('POST', '/api/drive', {**drive, 'sequence':2})
        self.assertFalse(self.dashboard.snapshot()['robot']['manual_active'])
        self.assertEqual(self.dashboard.app.motors.output.left, 0)
        self.dashboard.app.hardware=True  # retain mock drivers, exercise hardware API policy
        self.assertEqual(self.request('POST', '/api/drive', {**drive, 'sequence':4})[0], 200)
        self.assertEqual(self.request('POST', '/api/drive', {**drive, 'sequence':5, 'direction':'down'})[0], 400)
        self.assertEqual(self.request('POST', '/api/robot', {'action':'obstacle'})[0], 400)
        self.assertEqual(self.request('POST', '/api/robot', {'action':'face'})[0], 400)
        self.request('POST', '/api/robot', {'action':'stop'})

    def test_coach_preferences_and_simulated_face(self):
        self.assertEqual(self.request('POST', '/api/coach', {'action':'toggle'})[0], 200)
        self.assertEqual(self.request('POST', '/api/coach', {'action':'water'})[0], 200)
        self.request('POST', '/api/coach', {'action':'snooze'})
        state=self.dashboard.snapshot()
        self.assertFalse(state['attention']['enabled'])
        self.assertTrue(state['water_enabled'])
        self.assertGreater(state['attention']['snooze_seconds'], 290)
        self.request('POST', '/api/robot', {'action':'face'})
        self.assertFalse(self.dashboard.snapshot()['robot']['face_visible'])
        other=Dashboard(Config(), self.database)
        try:
            self.assertFalse(other.app.attention.enabled)
            self.assertTrue(other.app.water_enabled)
        finally:
            other.close()

    def test_emergency_reset_revokes_queued_drive_commands(self):
        time.sleep(.65)
        self.request('POST','/api/robot',{'action':'reset'})
        old_epoch=self.dashboard.drive_epoch
        payload={'client':'old-controller','sequence':1,'epoch':old_epoch,'direction':'up','speed':.15}
        self.assertEqual(self.request('POST','/api/drive',payload)[0],200)
        self.request('POST','/api/robot',{'action':'stop'})
        time.sleep(.6)
        self.request('POST','/api/robot',{'action':'reset'})
        self.assertNotEqual(old_epoch,self.dashboard.drive_epoch)
        self.assertEqual(self.request('POST','/api/drive',{**payload,'sequence':2})[0],400)
        self.assertFalse(self.dashboard.snapshot()['robot']['manual_active'])

    def test_autonomous_facing_manual_override_and_follow_toggle(self):
        time.sleep(.65)
        self.request('POST','/api/robot',{'action':'reset'})
        self.dashboard.app.camera.set(x=.7,detected=True)
        self.assertEqual(self.request('POST','/api/autonomy',{'action':'face'})[0],200)
        time.sleep(.1)
        state=self.dashboard.snapshot()
        self.assertGreater(state['robot']['left'],0)
        self.assertLess(state['robot']['right'],0)
        self.request('POST','/api/drive',{'client':'manual','sequence':1,'direction':'stop'})
        self.assertFalse(self.dashboard.snapshot()['autonomy']['active'])
        self.request('POST','/api/robot',{'action':'follow'})
        self.assertTrue(self.dashboard.snapshot()['robot']['follow'])
        self.request('POST','/api/robot',{'action':'follow'})
        self.assertFalse(self.dashboard.snapshot()['robot']['follow'])
        self.request('POST','/api/autonomy',{'action':'toggle'})
        self.assertTrue(self.dashboard.snapshot()['autonomy']['enabled'])
        self.request('POST','/api/autonomy',{'action':'park'})
        self.assertFalse(self.dashboard.snapshot()['autonomy']['enabled'])


if __name__ == '__main__':
    unittest.main()
