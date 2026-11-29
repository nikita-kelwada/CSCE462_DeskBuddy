import math
import os
import unittest

from deskbuddy.display_overlays import DisplayNotifications,focus_countdown
from deskbuddy.timer import Countdown


class OverlayStateTests(unittest.TestCase):
    def test_xp_and_level_expire_independently(self):
        n=DisplayNotifications();n.earned_xp(20,now=10);n.level_up(3,now=10.5)
        self.assertEqual(n.visible(now=11),{'xp':'+20 XP','level':'LEVEL UP!  Lv. 3'})
        self.assertIsNone(n.visible(now=12)['xp'])
        self.assertEqual(n.visible(now=12)['level'],'LEVEL UP!  Lv. 3')
        self.assertEqual(n.visible(now=13.5),{'xp':None,'level':None})

    def test_reward_bursts_coalesce_without_a_queue(self):
        n=DisplayNotifications();n.earned_xp(20,now=0);n.earned_xp(15,now=1)
        self.assertEqual(n.visible(now=1)['xp'],'+35 XP')
        self.assertIsNone(n.visible(now=3)['xp'])
        n.earned_xp(5,now=4);self.assertEqual(n.visible(now=4)['xp'],'+5 XP')

    def test_countdown_second_boundaries_and_automatic_hiding(self):
        self.assertEqual(focus_countdown(True,1500),'25:00')
        self.assertEqual(focus_countdown(True,1499.1),'25:00')
        self.assertEqual(focus_countdown(True,1499),'24:59')
        self.assertEqual(focus_countdown(True,.1),'00:01')
        for value in (0,-1,None,math.nan,math.inf):self.assertIsNone(focus_countdown(True,value))
        self.assertIsNone(focus_countdown(False,100))

    def test_existing_focus_timer_runs_independently_of_notifications(self):
        timer=Countdown();timer.start(5,100)
        n=DisplayNotifications();n.earned_xp(20,now=100)
        self.assertIsNone(n.visible(now=103)['xp'])
        self.assertEqual(focus_countdown(True,timer.remaining(103)),'00:02')
        timer.pause(103)
        self.assertEqual(focus_countdown(True,timer.remaining(200)),'00:02')
        timer.resume(200)
        self.assertIsNone(focus_countdown(True,timer.remaining(202)))
        timer.cancel();self.assertIsNone(focus_countdown(False,timer.remaining(202)))

    def test_invalid_events_do_not_mutate_existing_notifications(self):
        n=DisplayNotifications();n.earned_xp(20,now=10)
        for bad in (0,-1,True,1.5,'20',math.nan,1_000_001):
            with self.assertRaises(ValueError):n.earned_xp(bad,now=11)
            with self.assertRaises(ValueError):n.level_up(bad,now=11)
        self.assertEqual(n.visible(now=11)['xp'],'+20 XP')
        with self.assertRaises(ValueError):n.earned_xp(20,now=math.nan)


os.environ.setdefault('SDL_VIDEODRIVER','dummy')
os.environ.setdefault('SDL_AUDIODRIVER','dummy')
try:
    import pygame
except ImportError:
    pygame=None


@unittest.skipIf(pygame is None,'Pygame optional for core robot tests')
class OverlayRenderingTests(unittest.TestCase):
    def setUp(self):
        from deskbuddy.behaviors import Companion,State
        from deskbuddy.config import Config
        from deskbuddy.display import Display
        self.config=Config(fullscreen=False)
        self.display=Display(self.config)
        self.pet=Companion(self.config,10)
        self.pet.transition(State.FOCUS,10)
        self.character=self.display.character

    def tearDown(self):self.display.close()

    def test_top_right_countdown_cache_and_hide_on_stop(self):
        self.display.render(self.pet,10,'legacy safety label')
        r=self.character.overlay_renderer
        rect=r.last_rects['focus']
        self.assertGreater(rect.left,600);self.assertLess(rect.top,30)
        self.assertEqual(r.cache['focus'][0][0],'25:00')
        self.assertGreaterEqual(rect.height,28)
        cached=r.cache['focus'][1]
        self.display.render(self.pet,10.3,'')
        self.assertIs(cached,r.cache['focus'][1])
        self.display.render(self.pet,11,'')
        self.assertEqual(r.cache['focus'][0][0],'24:59')
        from deskbuddy.behaviors import State
        self.pet.transition(State.IDLE,11.1)
        self.display.render(self.pet,11.1,'')
        self.assertNotIn('focus',r.last_rects)

    def test_notifications_do_not_change_clip_or_animation_phase(self):
        self.display.render(self.pet,10,'')
        b=self.character.behavior
        b.paused=True
        phase,name=b.manager.player.elapsed,b.animation_name
        self.character.completion('task',xp=25,new_level=2,now=10.1)
        self.character.completion('habit',xp=15,now=10.2)
        self.display.render(self.pet,10.3,'')
        self.assertEqual(b.animation_name,name);self.assertEqual(b.manager.player.elapsed,phase)
        self.assertFalse(b.pending_celebration)
        r=self.character.overlay_renderer
        self.assertEqual(r.cache['xp'][0][0],'+40 XP')
        self.assertEqual(r.cache['level'][0][0],'LEVEL UP!  Lv. 2')
        self.assertLessEqual(r.last_rects['xp'].bottom,48)
        self.assertFalse(r.last_rects['xp'].colliderect(r.last_rects['focus']))
        self.assertFalse(r.last_rects['level'].colliderect(r.last_rects['xp']))
        self.display.render(self.pet,12.3,'')
        self.assertNotIn('xp',r.last_rects);self.assertIn('level',r.last_rects)
        self.assertEqual(r.cache['focus'][0][0],'24:58')
        self.display.render(self.pet,13.2,'')
        self.assertNotIn('level',r.last_rects)
        self.assertEqual(b.manager.player.elapsed,phase,'overlay time must pass even when the cat is paused')

    def test_larger_render_canvas_is_still_centered_and_background_is_black(self):
        from deskbuddy.behaviors import State
        self.pet.transition(State.IDLE,10)
        self.display.render(self.pet,10,'')
        self.assertEqual(self.character.behavior.manager.scaled_frame(6).get_size(),(384,384))
        self.assertEqual(self.display.canvas.get_at((0,0))[:3],(0,0,0))
        self.assertEqual(self.display.canvas.get_at((799,479))[:3],(0,0,0))
