"""Task editing and LED window controls; no physical robot outputs."""
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import MagicMock, patch

from deskbuddy.config import Config
from deskbuddy.web_app import Dashboard


class WebControlTests(unittest.TestCase):
    def test_time_goal_is_calculated_and_saved_in_sqlite(self):
        d=self.dashboard
        s=d.command('/api/settings',{'focus_seconds':1500,'break_seconds':300,'focus_goal_seconds':18000})
        self.assertEqual(s['focus_repeats'],10)
        self.assertEqual(s['focus_goal_seconds'],18000)
        restored=Dashboard(Config(),self.path)
        try:
            self.assertEqual(restored.snapshot()['focus_repeats'],10)
            self.assertEqual(restored.snapshot()['focus_goal_seconds'],18000)
        finally:restored.close()
        s=d.command('/api/settings',{'focus_seconds':1800,'break_seconds':300,'focus_goal_seconds':18000})
        self.assertEqual(s['focus_repeats'],9)
        d.command('/api/timer',{'action':'start'})
        self.assertEqual(d.snapshot()['cycles'],9)

    def test_invalid_plan_does_not_change_saved_settings(self):
        d=self.dashboard
        original=d.snapshot()
        for extra in ({'focus_repeats':0},{'focus_repeats':101},{'focus_repeats':True},
                      {'focus_goal_seconds':-1},{'focus_goal_seconds':float('nan')},
                      {'focus_goal_seconds':True},{'focus_goal_seconds':86401}):
            with self.assertRaises(ValueError):
                d.command('/api/settings',{'focus_seconds':30,'break_seconds':5,**extra})
            self.assertEqual(d.snapshot()['focus_seconds'],original['focus_seconds'])
        with self.assertRaises(ValueError):
            d.command('/api/settings',{'focus_seconds':1,'break_seconds':1,'focus_goal_seconds':18000})

    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.path=Path(self.temp.name)/'app.sqlite3'
        self.dashboard=Dashboard(Config(),self.path)

    def tearDown(self):
        self.dashboard.close();self.temp.cleanup()

    def test_edit_selected_completed_task_preserves_identity_and_progress(self):
        d=self.dashboard
        d.command('/api/tasks',{'title':'First draft','project':'Lab'})
        task_id=d.snapshot()['tasks'][0]['id']
        d.command('/api/tasks',{'action':'select','id':task_id})
        d.command('/api/tasks',{'action':'toggle','id':task_id})
        state=d.command('/api/tasks',{'action':'edit','id':task_id,'title':'Final draft','project':'CSCE 462'})
        self.assertEqual(state['active_task'],task_id)
        self.assertEqual(state['tasks'][0],dict(id=task_id,title='Final draft',project='CSCE 462',done=1))
        restored=Dashboard(Config(),self.path)
        try:self.assertEqual(restored.snapshot()['tasks'][0]['title'],'Final draft')
        finally:restored.close()

    def test_invalid_edit_does_not_destroy_existing_task(self):
        d=self.dashboard;d.command('/api/tasks',{'title':'Keep this'})
        task_id=d.snapshot()['tasks'][0]['id']
        for bad in ('',None,123,'x'*201):
            with self.assertRaises(ValueError):d.command('/api/tasks',{'action':'edit','id':task_id,'title':bad})
        self.assertEqual(d.snapshot()['tasks'][0]['title'],'Keep this')

    def test_display_request_is_queued_and_does_not_initialize_sdl_in_http_handler(self):
        d=self.dashboard
        with patch('deskbuddy.display.Display') as factory:
            state=d.command('/api/display',{'action':'open'})
            self.assertTrue(state['display']['requested']);self.assertFalse(state['display']['enabled'])
            factory.assert_not_called()
            d.display_step();factory.assert_called_once()
            self.assertTrue(d.snapshot()['display']['enabled'])
            window=d.app.display
            d.command('/api/display',{'action':'close'});d.display_step()
            window.close.assert_called_once()
            self.assertFalse(d.app.shutdown_event.is_set())
            self.assertFalse(d.snapshot()['display']['enabled'])

    def test_display_failure_is_reported_without_stopping_controller(self):
        d=self.dashboard
        with patch('deskbuddy.display.Display',side_effect=RuntimeError('missing display')):
            d.command('/api/display',{'action':'open'})
            with self.assertLogs(level='ERROR'):d.display_step()
        state=d.snapshot()
        self.assertTrue(state['display']['requested'])   # autonomous robot: keeps retrying
        self.assertIn('could not open',state['display']['error'])
        self.assertIsNone(state['error']);self.assertTrue(state['robot']['inhibited'])
        d.display_step()                                  # within the retry delay: no new attempt
        self.assertIsNone(d.app.display)

    def test_render_failure_closes_and_reopens_screen_without_stopping(self):
        d=self.dashboard
        window=MagicMock();window.events.return_value=[]
        window.render.side_effect=RuntimeError('Surfaces must not be locked during blit')
        with patch('deskbuddy.display.Display',return_value=window):
            d.command('/api/display',{'action':'open'})
            with self.assertLogs(level='ERROR'):d.display_step()
            window.close.assert_called_once()
            self.assertIsNone(d.app.display)
            self.assertFalse(d.app.shutdown_event.is_set())
            d.display_retry_at=0;window.render.side_effect=None
            d.display_step()
            self.assertIs(d.app.display,window)

    def test_reflection_preferences_persist_and_reject_invalid_input(self):
        d=self.dashboard
        d.command('/api/display',{'action':'settings','mirror':True,'rotate_180':True})
        restored=Dashboard(Config(),self.path)
        try:
            self.assertTrue(restored.snapshot()['display']['mirror'])
            self.assertTrue(restored.snapshot()['display']['rotate_180'])
        finally:restored.close()
        with self.assertRaises(ValueError):d.command('/api/display',{'action':'settings','mirror':'yes'})

    def test_manual_api_uses_same_fixed_speed_for_every_direction(self):
        d=self.dashboard
        fixed=min(d.app.config.forward_speed,d.app.config.reverse_speed,d.app.config.turn_speed)
        with patch.object(d.app,'drive') as drive:
            for sequence,direction in enumerate(('up','down','left','right')):
                d.command('/api/drive',dict(client='fixed-speed',sequence=sequence,
                          epoch=d.drive_epoch,direction=direction,speed=.01))
                self.assertEqual(drive.call_args.args[0],direction)
                self.assertEqual(drive.call_args.args[2],fixed)

    def test_short_lengths_persist_without_changing_running_timer(self):
        d=self.dashboard
        d.command('/api/settings',dict(focus_seconds=10,break_seconds=5))
        d.command('/api/timer',dict(action='start'))
        deadline=d.app.companion.timer.deadline
        d.command('/api/settings',dict(focus_seconds=7,break_seconds=3))
        self.assertEqual(d.app.companion.timer.deadline,deadline)
        self.assertEqual(d.app.companion.timer.total_seconds,10)
        restored=Dashboard(Config(),self.path)
        try:
            self.assertEqual(restored.snapshot()['focus_seconds'],7)
            self.assertEqual(restored.snapshot()['break_seconds'],3)
        finally:restored.close()


try:
    import pygame
except ImportError:
    pygame=None


@unittest.skipIf(pygame is None,'Pygame optional')
class DisplayAudioTests(unittest.TestCase):
    def test_closing_led_keeps_audio_and_focus_timer_running(self):
        with patch.dict(os.environ,{'SDL_VIDEODRIVER':'dummy','SDL_AUDIODRIVER':'dummy'}):
            d=Dashboard(Config(),':memory:',sound=True)
            try:
                self.assertTrue(d.snapshot()['audio']['available'])
                d.command('/api/timer',{'action':'start'})
                deadline=d.app.companion.timer.deadline
                d.command('/api/display',{'action':'open'});d.display_step()
                self.assertTrue(d.snapshot()['display']['enabled'])
                d.command('/api/display',{'action':'close'});d.display_step()
                self.assertFalse(d.snapshot()['display']['enabled'])
                self.assertTrue(pygame.mixer.get_init())
                self.assertEqual(d.app.companion.timer.deadline,deadline)
                self.assertEqual(d.snapshot()['state'],'focus')
                d.app.audio.play('tap')
            finally:d.close()

    def test_led_tracks_short_focus_pause_completion_and_sleep(self):
        from deskbuddy.behaviors import State
        with patch.dict(os.environ,{'SDL_VIDEODRIVER':'dummy','SDL_AUDIODRIVER':'dummy'}):
            d=Dashboard(Config(),':memory:')
            try:
                d.command('/api/settings',dict(focus_seconds=3,break_seconds=2))
                d.command('/api/display',dict(action='open'));d.display_step()
                window=d.app.display;cat=window.character;pet=d.app.companion
                cat.behavior.night_start=cat.behavior.night_end=None
                d.command('/api/timer',dict(action='start'))
                start=pet.timer.deadline-3
                window.render(pet,start,'')
                self.assertTrue(cat.behavior.focus_active)
                with patch.object(cat.overlay_renderer,'draw') as overlay:
                    d.command('/api/timer',dict(action='pause'))
                    remaining=pet.timer.remaining(start)
                    elapsed=cat.behavior.elapsed
                    window.render(pet,start+.2,'')
                    self.assertTrue(overlay.call_args.kwargs['focus_active'])
                    self.assertEqual(overlay.call_args.kwargs['remaining'],remaining)
                    self.assertGreater(cat.behavior.elapsed,elapsed) # Pet does not pause.
                    d.command('/api/timer',dict(action='resume'))
                    end=pet.timer.deadline+.01
                    pet.update(False,end);window.render(pet,end,'')
                    self.assertEqual(pet.state,State.CELEBRATION)
                    self.assertFalse(overlay.call_args.kwargs['focus_active'])
                self.assertFalse(cat.behavior.focus_active)
                self.assertTrue(cat.behavior.celebrating or cat.behavior.pending_celebration)
                self.assertEqual(d.snapshot()['display']['animation'],cat.behavior.animation_name)
                pet.transition(State.SLEEPING,end+1)
                window.render(pet,end+5,'')
                self.assertEqual(cat.behavior.animation_name,'sleeping')
                pet.transition(State.IDLE,end+6)
                window.render(pet,end+10,'')
                self.assertNotEqual(cat.behavior.animation_name,'sleeping')
            finally:d.close()
