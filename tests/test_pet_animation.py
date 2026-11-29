"""Asset extraction, deterministic playback and the cat-only display contract."""
import math
import os
from pathlib import Path
import random
import shutil
import subprocess
import sys
import tempfile
import unittest

os.environ.setdefault('SDL_VIDEODRIVER','dummy')
os.environ.setdefault('SDL_AUDIODRIVER','dummy')
try:
    import pygame
except ImportError:
    pygame = None
if pygame is not None:
    from deskbuddy.catmega_assets import load_catmega_assets
    from deskbuddy.pet_animation import PetAnimationBehavior
    from deskbuddy.sprite_animation import AnimationClip, AnimationManager, AnimationPlayer, SpriteSheet, pixel_scale

ROOT = Path(__file__).resolve().parents[1]


@unittest.skipIf(pygame is None,'Pygame is optional for core robot tests')
class SpriteAnimationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        pygame.display.init()
        pygame.display.set_mode((1,1))
        cls.assets = load_catmega_assets()

    @classmethod
    def tearDownClass(cls):
        pygame.quit()

    def test_original_strips_and_normalized_canvas(self):
        for name,count,path in [('idle',10,'MochiFree/Idle.png'),('box',4,'MochiFree/Box3.png')]:
            sheet = SpriteSheet(ROOT/'assets/cats'/path)
            raw = sheet.horizontal_strip((32,32),count)
            clip = self.assets.animations[name]
            self.assertEqual(len(clip.frames),count)
            for i,frame in enumerate(raw):
                self.assertEqual(frame.get_size(),(32,32))
                expected = sheet.surface.subsurface((i*32,0,32,32))
                self.assertEqual(pygame.image.tobytes(frame,'RGBA'),pygame.image.tobytes(expected,'RGBA'))
                self.assertEqual(pygame.image.tobytes(clip.frames[i],'RGBA'),pygame.image.tobytes(pixel_scale(frame,factor=2),'RGBA'))
        self.assertTrue({'idle','sitting','sleeping','box'}.issubset(self.assets.animations))
        self.assertTrue(all(f.get_size()==(64,64) for c in self.assets.animations.values() for f in c.frames))

    def test_sleep_rectangles_are_exact_original_regions(self):
        source = self.assets.sheets['pochi'].surface
        for i,frame in enumerate(self.assets.animations['sleeping'].frames):
            self.assertEqual(pygame.image.tobytes(frame,'RGBA'),pygame.image.tobytes(source.subsurface((i*64,128,64,64)),'RGBA'))
            self.assertGreater(pygame.mask.from_surface(frame).count(),0)
            self.assertEqual(frame.get_at((0,0)).a,0)

    def test_siamese_approach_uses_all_original_jump_frames(self):
        sheet = SpriteSheet(ROOT/'assets/cats/Siamese/JumpCatttt.png', (416,32))
        clip = self.assets.animations['approach']
        self.assertEqual(len(clip.frames),13)
        for frame, source in zip(clip.frames,sheet.horizontal_strip((32,32),13)):
            self.assertEqual(pygame.image.tobytes(frame,'RGBA'),
                             pygame.image.tobytes(pixel_scale(source,factor=2),'RGBA'))

    def test_ui_crops_have_expected_geometry_and_alpha(self):
        for name in ('play_outline','pause','stop','check_filled','paw_peach'):
            frame = self.assets.ui[name]
            self.assertEqual(frame.get_size(),(16,16))
            self.assertTrue(frame.get_flags() & pygame.SRCALPHA)
            self.assertGreater(pygame.mask.from_surface(frame).count(),0)
        self.assertEqual(self.assets.ui['red_bar'].get_size(),(53,7))
        self.assertEqual(self.assets.ui['status_panel'].get_size(),(80,32))

    def test_nearest_neighbour_keeps_colours_and_alpha(self):
        original = pygame.Surface((2,2),pygame.SRCALPHA)
        colors = [(255,0,0,255),(0,255,0,100),(0,0,255,255),(0,0,0,0)]
        for i,color in enumerate(colors):original.set_at((i%2,i//2),color)
        scaled = pixel_scale(original,factor=4)
        for y in range(8):
            for x in range(8):self.assertEqual(tuple(scaled.get_at((x,y))),tuple(original.get_at((x//4,y//4))))

    def test_bad_geometry_fps_and_scale_fail_clearly(self):
        sheet = self.assets.sheets['idle']
        for rect in ((-1,0,32,32),(300,0,32,32),(0,0,0,32),(0.5,0,1,1)):
            with self.assertRaises(ValueError):sheet.frame(rect)
        for fps in (0,-1,math.nan,math.inf,True):
            with self.assertRaises(ValueError):AnimationClip((sheet.frame((0,0,32,32)),),fps=fps)
        with self.assertRaises(ValueError):pixel_scale(sheet.surface,factor=0)
        with self.assertRaises(ValueError):load_catmega_assets(fps={'invented':4})

    def test_optional_celebration_sheets_extract_original_frames_when_available(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp)/'CatMegaFree'
            shutil.copytree(ROOT/'assets/cats',root)
            for name,color in [('Dance',(200,100,50,255)),('Excited',(100,200,50,255))]:
                sheet=pygame.Surface((96,32),pygame.SRCALPHA)
                pygame.draw.rect(sheet,color,(5,5,10,10))
                pygame.draw.rect(sheet,color,(38,6,10,10))
                pygame.draw.rect(sheet,color,(71,7,10,10))
                pygame.image.save(sheet,str(root/'MochiFree'/f'{name}.png'))
            assets=load_catmega_assets(root)
            for name in ('dance','excited'):
                self.assertEqual(len(assets.animations[name].frames),3)
                self.assertEqual(assets.animations[name].frames[0].get_size(),(64,64))
                self.assertEqual(assets.animations[name].frames[0].get_at((0,0)).a,0)
            chilling=pygame.Surface((128,64),pygame.SRCALPHA)
            pygame.draw.rect(chilling,(100,100,200,255),(8,8,20,20))
            pygame.image.save(chilling,str(root/'PochiFree'/'Chilling.png'))
            with_chilling=load_catmega_assets(root)
            self.assertEqual(len(with_chilling.animations['chilling'].frames),2)
            self.assertEqual(with_chilling.animations['chilling'].frames[0].get_size(),(64,64))
            # A poster/preview or differently arranged sheet must not be guessed.
            pygame.image.save(pygame.Surface((120,60)),str(root/'MochiFree'/'Dance.png'))
            with self.assertRaisesRegex(ValueError,'inspect this sheet'):
                load_catmega_assets(root)

    def test_timing_loop_once_and_pause(self):
        frames = self.assets.animations['idle'].frames[:4]
        looping = AnimationPlayer(AnimationClip(frames,fps=4))
        looping.update(.25);self.assertEqual(looping.frame_index,1)
        looping.update(.75);self.assertEqual(looping.frame_index,0)
        looping.paused=True;looping.update(10);self.assertEqual(looping.frame_index,0)
        once = AnimationPlayer(AnimationClip(frames,fps=4,loop=False))
        once.update(.75);self.assertFalse(once.finished);self.assertEqual(once.frame_index,3)
        once.update(.25);self.assertTrue(once.finished);self.assertEqual(once.frame_index,3)
        once.update(100);self.assertEqual(once.frame_index,3)
        once.restart();self.assertFalse(once.finished);self.assertEqual(once.frame_index,0)
        for dt in (-1,math.nan,math.inf,True):
            with self.assertRaises(ValueError):once.update(dt)

    def test_manager_switch_cache_and_once_return_with_overrun(self):
        manager = AnimationManager(self.assets.animations)
        manager.update(.2)
        self.assertFalse(manager.play('idle'))
        self.assertAlmostEqual(manager.player.elapsed,.2)
        first = manager.scaled_frame(3)
        self.assertIs(first,manager.scaled_frame(3))
        manager.play('box',loop=False,return_to='idle')
        manager.update(manager.player.clip.duration+.25)
        self.assertEqual(manager.name,'idle')
        self.assertEqual(manager.completed_animation,'box')
        self.assertAlmostEqual(manager.player.elapsed,.25)
        with self.assertRaises(KeyError):manager.play('jumping')


@unittest.skipIf(pygame is None,'Pygame is optional for core robot tests')
class BehaviorTests(unittest.TestCase):
    def setUp(self):
        frames = tuple(pygame.Surface((4,4),pygame.SRCALPHA) for _ in range(4))
        self.clips = {'idle':AnimationClip(frames,4), 'sitting':AnimationClip(frames[:1],1),
                      'box':AnimationClip(frames[:2],4), 'sleeping':AnimationClip(frames[:2],2)}

    def make(self,**kwargs):
        defaults = dict(rng=random.Random(3),hold_seconds=(2,2),inactivity_seconds=10000,night_start=None,night_end=None)
        defaults.update(kwargs)
        return PetAnimationBehavior(self.clips,**defaults)

    def test_approach_loops_without_restarting_then_returns_to_original_idle(self):
        self.clips['approach'] = AnimationClip(self.clips['idle'].frames,4)
        b = self.make()
        b.set_approaching(True)
        b.update(.25,hour=12)
        self.assertEqual(b.animation_name,'approach')
        self.assertEqual(b.manager.player.frame_index,1)
        b.set_approaching(True)
        self.assertEqual(b.manager.player.frame_index,1)
        b.update(1,hour=12)
        self.assertEqual(b.manager.player.frame_index,1)
        b.set_approaching(False)
        self.assertEqual(b.animation_name,'idle')
        self.assertIs(b.manager.player.clip,self.clips['idle'])
        self.assertNotIn('approach',b.choices)

    def test_waiting_stays_in_the_box_until_the_user_returns(self):
        b = self.make()
        b.set_waiting(True)
        self.assertEqual((b.animation_name, b.mode), ('box', 'waiting'))
        for _ in range(20):                                         # many hold periods: never idle
            b.update(.5, hour=12)
            self.assertEqual(b.animation_name, 'box')
        b.set_waiting(False)
        self.assertEqual(b.animation_name, 'idle')

    def test_older_asset_packs_keep_idle_when_approach_is_unavailable(self):
        b = self.make()
        b.set_approaching(True)
        self.assertEqual(b.animation_name,'idle')
        self.assertFalse(b.approaching)

    def test_completion_waits_for_full_cycle_then_returns_to_normal(self):
        b = self.make();b.update(.3,hour=12);b.completion('task')
        b.update(.69,hour=12);self.assertEqual(b.animation_name,'idle')
        b.update(.01,hour=12);self.assertEqual(b.mode,'celebrating');self.assertEqual(b.animation_name,'box')
        for _ in range(5):b.update(.5,hour=12)
        self.assertEqual(b.mode,'celebrating')
        b.update(.5,hour=12);self.assertEqual(b.mode,'normal');self.assertEqual(b.animation_name,'idle')

    def test_focus_is_background_and_uses_identical_random_sequence(self):
        normal,focus = self.make(),self.make()
        focus.set_focus(True)
        for _ in range(200):
            normal.update(.25,hour=12);focus.update(.25,hour=12)
            self.assertEqual(normal.animation_name,focus.animation_name)
            self.assertEqual(normal.manager.player.frame_index,focus.manager.player.frame_index)
        self.assertEqual(focus.mode,'focus')
        focus.completion('focus');self.assertFalse(focus.focus_active)

    def test_task_during_focus_preserves_focus_after_celebration(self):
        b=self.make();b.set_focus(True);b.completion('habit');b.update(1,hour=12)
        for _ in range(6):b.update(.5,hour=12)
        self.assertEqual(b.mode,'focus')

    def test_both_celebrations_are_used_without_repeating_or_entering_idle_pool(self):
        self.clips.update(dance=self.clips['box'],excited=self.clips['box'])
        b=self.make()
        self.assertEqual(b.celebration_choices,('dance','excited'))
        b.completion('task');b.update(1,hour=12)
        first=b.animation_name
        self.assertIn(first,('dance','excited'))
        for _ in range(6):b.update(.5,hour=12)
        self.assertEqual(b.animation_name,'idle')
        b.completion('habit');b.update(1,hour=12)
        self.assertIn(b.animation_name,('dance','excited'))
        self.assertNotEqual(first,b.animation_name)
        self.assertNotIn('dance',b.choices)
        self.assertNotIn('excited',b.choices)

    def test_focus_pool_uses_available_reference_poses_without_cutting_a_clip(self):
        for name in ('waiting','licking','chilling','box1','box2'):
            self.clips[name]=self.clips['idle']
        b=self.make()
        self.assertEqual(set(b.focus_choices),{'waiting','licking','chilling','box1','box2','box'})
        b.update(.3,hour=12)
        b.set_focus(True)
        self.assertEqual(b.animation_name,'idle')
        self.assertAlmostEqual(b.manager.player.elapsed,.3)
        b.update(.7,hour=12);b.update(1,hour=12)
        self.assertIn(b.animation_name,b.focus_choices)
        self.assertEqual(b.mode,'focus')
        self.assertNotIn('dance',b.focus_choices)

    def test_night_sleep_and_day_wake_at_cycle_boundaries(self):
        b=self.make(night_start=22,night_end=7)
        b.update(.5,hour=23);self.assertEqual(b.animation_name,'idle')
        b.update(.5,hour=23);self.assertEqual(b.animation_name,'sleeping')
        b.update(.5,hour=8);self.assertEqual(b.animation_name,'sleeping')
        b.update(.5,hour=8);self.assertEqual(b.animation_name,'idle')

    def test_inactivity_sleeps_but_focus_prevents_inactivity_sleep(self):
        b=self.make(inactivity_seconds=2);b.update(1,hour=12);b.update(1,hour=12)
        self.assertEqual(b.mode,'sleeping')
        b.activity();b.update(1,hour=12);self.assertEqual(b.mode,'normal')
        focus=self.make(inactivity_seconds=2);focus.set_focus(True)
        for _ in range(10):focus.update(1,hour=12)
        self.assertNotEqual(focus.mode,'sleeping')

    def test_random_changes_are_infrequent_and_at_cycle_boundaries(self):
        b=self.make(hold_seconds=(4,6))
        last_change=0;last_name=b.animation_name
        for _ in range(500):
            previous_duration=b.manager.player.clip.duration
            previous_phase=b.manager.player.elapsed
            b.update(.1,hour=12)
            if b.animation_name!=last_name:
                self.assertGreaterEqual(b.elapsed-last_change,4-1e-8)
                self.assertAlmostEqual(b.manager.player.elapsed,0,places=7)
                self.assertAlmostEqual(previous_phase+.1,previous_duration,places=7)
                last_name=b.animation_name;last_change=b.elapsed
        self.assertGreater(b.weights[0],sum(b.weights[1:]))

    def test_bursts_coalesce_and_large_updates_are_bounded(self):
        b=self.make()
        for _ in range(1000):b.completion('task')
        b.update(1,hour=12);self.assertFalse(b.pending_celebration)
        b.update(1_000_000,hour=12)
        self.assertLess(b.manager.player.elapsed,b.manager.player.clip.duration)
        self.assertIn(b.animation_name,self.clips)

    def test_pause_and_invalid_input(self):
        b=self.make();b.paused=True;b.update(100,hour=23);self.assertEqual(b.elapsed,0)
        for dt in (-1,math.nan,math.inf,True):
            with self.assertRaises(ValueError):b.update(dt,hour=12)
        with self.assertRaises(ValueError):b.update(.1,hour=24)
        with self.assertRaises(ValueError):b.completion('feeding')


@unittest.skipIf(pygame is None,'Pygame is optional for core robot tests')
class DisplayContractTests(unittest.TestCase):
    def test_task_api_shows_actual_first_completion_reward_only(self):
        from unittest.mock import Mock
        from deskbuddy.config import Config
        from deskbuddy.web_app import Dashboard
        dashboard = Dashboard(Config(),':memory:')
        display = Mock()
        dashboard.app.display = display
        try:
            dashboard.command('/api/tasks',{'title':'Finish the report'})
            task_id = dashboard.snapshot()['tasks'][0]['id']
            dashboard.command('/api/tasks',{'action':'toggle','id':task_id})
            display.character.completion.assert_called_once_with('task',xp=10)
            dashboard.command('/api/tasks',{'action':'toggle','id':task_id})
            display.character.completion.assert_called_once_with('task',xp=10)
        finally:dashboard.close()

    def test_idle_display_has_only_the_cat_no_legacy_labels(self):
        from deskbuddy.behaviors import Companion,State
        from deskbuddy.config import Config
        from deskbuddy.display import Display
        config=Config(width=320,height=240,fullscreen=False)
        display=Display(config)
        try:
            companion=Companion(config,0);companion.transition(State.IDLE,0)
            display.render(companion,0,'SAFETY TEXT MUST NOT APPEAR')
            expected=pygame.Surface((320,240));expected.fill((0,0,0))
            display.character.behavior.draw(expected,scale=2)
            self.assertEqual(pygame.image.tobytes(display.canvas,'RGB'),pygame.image.tobytes(expected,'RGB'))
            self.assertEqual(display.canvas.get_at((0,0))[:3],(0,0,0))
        finally:display.close()

    def test_demo_runs_without_gpio_camera_or_web_and_stays_black(self):
        with tempfile.TemporaryDirectory() as temp:
            path=Path(temp)/'frame.png'
            result=subprocess.run([sys.executable,'sprite_demo.py','--no-night','--duration','.2','--screenshot',str(path)],
                                  cwd=ROOT,capture_output=True,text=True,timeout=10,
                                  env={**os.environ,'SDL_VIDEODRIVER':'dummy','SDL_AUDIODRIVER':'dummy'})
            self.assertEqual(result.returncode,0,result.stderr)
            frame=pygame.image.load(str(path))
            self.assertEqual(frame.get_size(),(800,480))
            self.assertEqual(frame.get_at((0,0))[:3],(0,0,0))
            self.assertEqual(frame.get_at((799,479))[:3],(0,0,0))
            self.assertGreater(sum(frame.get_at((x,y))[:3]!=(0,0,0) for x in range(250,550) for y in range(100,400)),0)
