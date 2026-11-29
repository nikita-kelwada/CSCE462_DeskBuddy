"""Currency, recovery, atomic purchases, legacy migration and original avatar assets."""
from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
import sqlite3
import tempfile
import threading
import time
import unittest

from deskbuddy.avatars import AVATARS, DEFAULT_AVATAR
from deskbuddy.behaviors import State
from deskbuddy.config import Config
from deskbuddy.rewards import Rewards
from deskbuddy.web_app import Dashboard


class RewardTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.path = Path(self.temp.name)/'rewards.sqlite3'
        self.d = Dashboard(Config(focus_seconds=1500,break_seconds=300),self.path)

    def tearDown(self):
        self.d.close()
        self.temp.cleanup()

    def balance(self):
        return self.d.snapshot()['rewards']['balance']

    def settle(self):
        with self.d.lock:
            self.d._settle_rewards()
            self.d._checkpoint(time.monotonic())
            self.d.db.commit()

    def seed(self, amount):
        self.d.rewards.award('test-seed',amount,'Test fixture')

    def test_focus_minutes_break_completion_and_duplicate_events(self):
        for minutes in (25,45):
            with self.subTest(minutes=minutes):
                self.d.command('/api/settings',{'focus_seconds':minutes*60,'break_seconds':300})
                self.d.command('/api/timer',{'action':'start'})
                pet=self.d.app.companion
                phase_id=pet.reward_phase_id
                pet.update(True,pet.timer.deadline)
                self.settle()
                expected=minutes+(30 if minutes==45 else 0)
                self.assertEqual(self.balance(),expected)
                self.assertEqual(self.d.rewards.award('phase:'+phase_id,minutes,'focus_complete'),0)
                self.assertEqual(self.balance(),expected)
                pet.update(True,pet.entered+self.d.app.config.celebration_seconds)
                self.assertEqual(pet.state,State.BREAK)
                self.assertTrue(pet.acknowledge(pet.entered))
                break_id=pet.reward_phase_id
                pet.update(True,pet.timer.deadline)
                self.settle()
                self.assertEqual(self.balance(),expected+5)
                self.assertEqual(self.d.rewards.award('phase:'+break_id,5,'break_complete'),0)

    def test_partial_minutes_are_not_rounded_up(self):
        self.d.command('/api/settings',{'focus_seconds':119,'break_seconds':5})
        self.d.command('/api/timer',{'action':'start'})
        pet=self.d.app.companion
        pet.update(True,pet.timer.deadline)
        self.settle()
        self.assertEqual(self.balance(),1)

    def test_pause_resume_abandon_and_zero_floor(self):
        self.seed(7)
        self.d.command('/api/timer',{'action':'start'})
        self.d.command('/api/timer',{'action':'pause'})
        self.d.command('/api/timer',{'action':'resume'})
        self.assertEqual(self.balance(),7)
        self.d.command('/api/timer',{'action':'reset'})
        self.assertEqual(self.balance(),2)
        self.d.command('/api/timer',{'action':'reset'})
        self.assertEqual(self.balance(),2)
        self.d.command('/api/timer',{'action':'start'})
        self.d.command('/api/timer',{'action':'reset'})
        self.assertEqual(self.balance(),0)
        self.d.command('/api/timer',{'action':'break'})
        self.d.command('/api/timer',{'action':'reset'})
        self.assertEqual(self.balance(),0,'An unfinished break has no reward or penalty')

    def test_task_rewards_cannot_be_farmed_and_deleted_ids_can_be_reused(self):
        self.d.command('/api/tasks',{'title':'Build prototype'})
        task=self.d.snapshot()['tasks'][0]['id']
        for _ in range(5):
            self.d.command('/api/tasks',{'action':'toggle','id':task})
        self.assertEqual(self.balance(),10)
        self.d.command('/api/tasks',{'action':'delete','id':task})
        self.d.command('/api/tasks',{'title':'Write report'})
        new_task=self.d.snapshot()['tasks'][0]['id']
        self.assertEqual(new_task,task)  # legacy INTEGER PRIMARY KEY may reuse numeric IDs
        self.d.command('/api/tasks',{'action':'toggle','id':new_task})
        self.assertEqual(self.balance(),20)

    def test_shop_ownership_balance_and_free_equipping(self):
        self.assertEqual(self.balance(),0)
        initial=self.d.snapshot()['rewards']
        self.assertEqual(initial['equipped'],DEFAULT_AVATAR)
        self.assertEqual([a['id'] for a in initial['avatars'] if a['owned']],[DEFAULT_AVATAR])
        for action,avatar in (('buy','black'),('equip','black'),('buy',DEFAULT_AVATAR),('buy','../bad')):
            with self.assertRaises(ValueError):
                self.d.command('/api/avatars',{'action':action,'avatar':avatar})
        self.assertEqual(self.balance(),0)
        self.seed(30)
        self.d.command('/api/avatars',{'action':'buy','avatar':'black'})
        self.assertEqual(self.balance(),5)

        self.assertEqual(self.d.snapshot()['rewards']['equipped'],DEFAULT_AVATAR,'Buying does not silently equip')
        for avatar in ('black',DEFAULT_AVATAR,'black'):
            self.d.command('/api/avatars',{'action':'equip','avatar':avatar})
            self.assertEqual(self.d.app.companion.avatar_id,avatar)
            self.assertEqual(self.balance(),5)
        with self.assertRaises(ValueError):self.d.rewards.buy('black')
        self.assertEqual(self.balance(),5)

    def test_concurrent_different_purchases_cannot_overdraw_last_25_xp(self):
        self.seed(25)
        barrier=threading.Barrier(2)
        def buy(avatar):
            db=sqlite3.connect(str(self.path),timeout=5)
            try:
                store=Rewards(db)
                barrier.wait(timeout=5)
                try:store.buy(avatar);return True
                except ValueError:return False
            finally:db.close()
        with ThreadPoolExecutor(max_workers=2) as executor:
            results=list(executor.map(buy,('black','brown')))
        self.assertEqual(sorted(results),[False,True])
        self.assertEqual(self.balance(),0)

    def test_invalid_checkpoint_does_not_penalize_a_recovered_user(self):
        import json
        self.seed(30)
        invalid={'state':'focus','remaining':30,'total':60,'planned':60,
                 'cycle':1,'cycles':2,'focus_length':-1,'break_length':5}
        self.d.db.execute('INSERT OR REPLACE INTO runtime VALUES(1,?)',(json.dumps(invalid),))
        self.d.db.commit()
        other=None
        try:
            with self.assertLogs(level='WARNING'):
                other=Dashboard(Config(),self.path)
            other._settle_rewards()
            self.assertEqual(other.snapshot()['rewards']['balance'],30)
        finally:
            if other:other.close()

    def test_restart_preserves_wallet_ownership_equipment_and_phase_identity(self):
        self.seed(60)
        self.d.command('/api/avatars',{'action':'buy','avatar':'christmas'})
        self.d.command('/api/avatars',{'action':'equip','avatar':'christmas'})
        self.d.command('/api/tasks',{'title':'No duplicate after restart'})
        task=self.d.snapshot()['tasks'][0]['id']
        self.d.command('/api/tasks',{'action':'toggle','id':task})
        self.d.command('/api/timer',{'action':'start'})
        phase_id=self.d.app.companion.reward_phase_id
        self.d.close()
        self.d=Dashboard(Config(),self.path)
        self.assertEqual(self.balance(),45)
        self.assertEqual(self.d.app.companion.avatar_id,'christmas')
        self.assertEqual(self.d.app.companion.reward_phase_id,phase_id)
        self.assertTrue(self.d.snapshot()['paused'])
        self.d.command('/api/tasks',{'action':'toggle','id':task})
        self.d.command('/api/tasks',{'action':'toggle','id':task})
        self.assertEqual(self.balance(),45)
        self.d.command('/api/timer',{'action':'reset'})
        self.assertEqual(self.balance(),40)

    def test_celebration_break_recovery_and_replayed_checkpoint_are_idempotent(self):
        self.d.command('/api/timer',{'action':'start'})
        pet=self.d.app.companion
        self.d._checkpoint(time.monotonic())
        saved_focus=self.d.db.execute('SELECT payload FROM runtime').fetchone()[0]
        pet.update(True,pet.timer.deadline)
        self.settle()
        break_id=pet.next_break_reward_id
        self.assertEqual(self.balance(),25)
        self.d.close()
        self.d=Dashboard(Config(),self.path)
        self.assertEqual(self.d.app.companion.reward_phase_id,break_id)
        self.d.command('/api/timer',{'action':'resume'})
        self.d.app.companion.update(True,self.d.app.companion.timer.deadline)
        self.settle()
        self.assertEqual(self.balance(),30)
        # Replay a stale pre-completion checkpoint: the same phase cannot pay twice.
        self.d.db.execute('INSERT OR REPLACE INTO runtime VALUES(1,?)',(saved_focus,))
        self.d.db.commit()
        other=Dashboard(Config(),self.path)
        try:
            other.command('/api/timer',{'action':'resume'})
            other.app.companion.update(True,other.app.companion.timer.deadline)
            other._settle_rewards()
            other.db.commit()
            self.assertEqual(other.snapshot()['rewards']['balance'],30)
        finally:other.close()

    def test_each_round_of_repeated_plan_pays_once(self):
        self.d.command('/api/settings',{'focus_seconds':120,'break_seconds':5,'focus_repeats':2})
        self.d.command('/api/timer',{'action':'start'})
        pet=self.d.app.companion
        for _ in range(2):
            pet.update(True,pet.timer.deadline)
            self.settle()
            pet.update(True,pet.entered+self.d.app.config.celebration_seconds)
            self.assertTrue(pet.acknowledge(pet.entered))
            pet.update(True,pet.timer.deadline)
            self.settle()
            if pet.focus_pending:
                pet.start_next_round(pet.timer.deadline)
        self.assertEqual(self.balance(),14)
        self.assertEqual(len(self.d.db.execute("SELECT * FROM xp_events WHERE reason IN ('focus_complete','break_complete')").fetchall()),4)

    def test_waiting_break_and_next_focus_keep_reward_identity_across_restart(self):
        self.d.command('/api/settings',{'focus_seconds':120,'break_seconds':5,'focus_repeats':2})
        self.d.command('/api/timer',{'action':'start'})
        pet=self.d.app.companion
        pet.update(True,pet.timer.deadline)
        pet.update(True,pet.entered+self.d.app.config.celebration_seconds)
        self.assertTrue(pet.break_pending)
        break_id=pet.reward_phase_id
        self.settle()
        self.d.close()
        self.d=Dashboard(Config(),self.path)
        self.assertEqual(self.d.app.companion.reward_phase_id,break_id)
        self.d.command('/api/timer',{'action':'resume'})
        pet=self.d.app.companion
        pet.update(True,pet.timer.deadline)
        self.assertTrue(pet.focus_pending)
        self.settle()
        self.assertEqual(self.balance(),7)
        # Repeated waiting ticks, and recovering that completed break, cannot repay it.
        pet.update(True,pet.timer.deadline+1)
        self.settle()
        self.d.close()
        self.d=Dashboard(Config(),self.path)
        self.d.command('/api/timer',{'action':'resume'})
        pet=self.d.app.companion
        pet.update(True,pet.timer.deadline)
        self.settle()
        self.assertEqual(self.balance(),7)

    def test_purchase_transaction_rolls_back_on_insert_failure(self):
        self.seed(30)
        self.d.db.execute("CREATE TRIGGER reject_purchase BEFORE INSERT ON owned_avatars WHEN NEW.avatar_id='black' BEGIN SELECT RAISE(ABORT,'test failure'); END")
        with self.assertRaises(sqlite3.IntegrityError):self.d.rewards.buy('black')
        self.assertEqual(self.balance(),30)
        self.assertFalse(next(a for a in self.d.snapshot()['rewards']['avatars'] if a['id']=='black')['owned'])

    def test_concurrent_purchase_only_charges_once(self):
        self.seed(60)
        barrier=threading.Barrier(2)
        def buy():
            db=sqlite3.connect(str(self.path),timeout=5)
            try:
                store=Rewards(db)
                barrier.wait(timeout=5)
                try:store.buy('black');return True
                except ValueError:return False
            finally:db.close()
        with ThreadPoolExecutor(max_workers=2) as executor:
            results=list(executor.map(lambda _:buy(),range(2)))
        self.assertEqual(sorted(results),[False,True])
        self.assertEqual(self.balance(),35)


class LegacyMigrationTests(unittest.TestCase):
    def test_existing_tasks_settings_and_sessions_survive_without_retroactive_xp(self):
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/'legacy.sqlite3'
            db=sqlite3.connect(str(path))
            db.executescript('''CREATE TABLE tasks(id INTEGER PRIMARY KEY,title TEXT,project TEXT,done INTEGER);
                CREATE TABLE sessions(id INTEGER PRIMARY KEY,finished_at TEXT,seconds REAL,task_title TEXT);
                CREATE TABLE settings(key TEXT PRIMARY KEY,value REAL);
                INSERT INTO tasks VALUES(1,'Done before upgrade','Report',1);
                INSERT INTO tasks VALUES(2,'Pending','Lab',0);
                INSERT INTO sessions VALUES(1,'2026-11-29T10:00:00+00:00',1500,'Study');
                INSERT INTO settings VALUES('focus_seconds',2700);''')
            db.commit();db.close()
            d=Dashboard(Config(),path)
            try:
                state=d.snapshot()
                self.assertEqual(state['rewards']['balance'],0)
                self.assertEqual(state['focus_seconds'],2700)
                self.assertEqual(len(state['sessions']),1)
                self.assertEqual(len(state['tasks']),2)
                d.command('/api/tasks',{'action':'toggle','id':1})
                d.command('/api/tasks',{'action':'toggle','id':1})
                self.assertEqual(d.snapshot()['rewards']['balance'],0)
                d.command('/api/tasks',{'action':'toggle','id':2})
                self.assertEqual(d.snapshot()['rewards']['balance'],10)
            finally:d.close()


class AvatarAssetsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        try:
            import pygame
        except ImportError:
            raise unittest.SkipTest('Pygame not installed')
        os.environ.setdefault('SDL_VIDEODRIVER','dummy')
        pygame.display.init();pygame.font.init();pygame.display.set_mode((1,1))

    @classmethod
    def tearDownClass(cls):
        import pygame
        pygame.quit()

    def test_all_avatars_use_exact_original_frames_and_transparency(self):
        import pygame
        from deskbuddy.catmega_assets import load_avatar_animations
        from deskbuddy.sprite_animation import pixel_scale
        self.assertEqual(len(AVATARS),12)
        for avatar in AVATARS.values():
            clips=load_avatar_animations(avatar.id)
            for kind,key,count in (('idle','idle',avatar.idle_frames),('movement','approach',avatar.movement_frames)):
                source=pygame.image.load(str(avatar.path(kind)))
                self.assertEqual(source.get_size(),(32*count,32))
                self.assertEqual(len(clips[key].frames),count)
                for i,frame in enumerate(clips[key].frames):
                    expected=pixel_scale(source.subsurface((i*32,0,32,32)),factor=2)
                    self.assertEqual(pygame.image.tobytes(frame,'RGBA'),pygame.image.tobytes(expected,'RGBA'))
                    self.assertEqual(frame.get_at((0,0)).a,0)
                self.assertEqual(clips[key].fps,8 if kind=='idle' else 10)
        default=pygame.image.load(str(AVATARS['mochi'].path('idle')))
        classical=pygame.image.load(str(AVATARS['classical'].path('idle')))
        self.assertNotEqual(pygame.image.tobytes(default.subsurface((0,0,32,32)),'RGBA'),
                            pygame.image.tobytes(classical.subsurface((0,0,32,32)),'RGBA'))

    def test_live_equipping_changes_idle_jump_and_preserves_other_states(self):
        import pygame
        from deskbuddy.catmega_character import CatMegaCharacter
        from deskbuddy.behaviors import Companion
        from deskbuddy.paths import CATS
        c=Config()
        character=CatMegaCharacter(c,CATS)
        base=character.assets.animations.copy()
        companion=Companion(c,0)
        companion.transition(State.IDLE,0)
        surface=pygame.Surface((800,480))
        character.draw(pygame,surface,companion,0)
        companion.avatar_id='black'
        character.draw(pygame,surface,companion,.1)
        self.assertEqual(character.avatar_id,'black')
        self.assertEqual(len(character.behavior.manager.player.clip.frames),7)
        for key in ('box','sleeping'):
            self.assertIs(character.assets.animations[key],base[key])
        self.assertIs(character.assets.animations['sitting'].frames[0],character.assets.animations['idle'].frames[0])
        self.assertIsNot(character.assets.animations['sitting'],base['sitting'])
        companion.approaching=True
        character.draw(pygame,surface,companion,.2)
        self.assertEqual(character.behavior.animation_name,'approach')
        black=character.behavior.manager.player.clip
        companion.avatar_id='christmas'
        character.draw(pygame,surface,companion,.3)
        self.assertEqual(character.behavior.animation_name,'approach')
        self.assertIsNot(character.behavior.manager.player.clip,black)
        companion.avatar_id=DEFAULT_AVATAR
        character.draw(pygame,surface,companion,.4)
        self.assertIs(character.behavior.manager.player.clip,base['approach'])
        self.assertIs(character.assets.animations['sitting'],base['sitting'])

    def test_shared_state_effects_and_sitting_use_each_equipped_avatar(self):
        import pygame
        from deskbuddy.catmega_character import CatMegaCharacter
        from deskbuddy.behaviors import Companion
        from deskbuddy.paths import CATS
        for avatar_id in AVATARS:
            character=CatMegaCharacter(Config(),CATS)
            pet=Companion(Config(),0)
            pet.avatar_id=avatar_id
            surface=pygame.Surface((800,480))
            for index,state in enumerate((State.IDLE,State.GREETING,State.FOCUS,State.BREAK,State.WAITING)):
                with self.subTest(avatar=avatar_id,state=state):
                    now=index*.1
                    pet.transition(state,now)
                    character.equip_avatar(avatar_id)
                    character.behavior.manager.play('sitting',restart=True)
                    surface.fill((0,0,0))
                    character.draw(pygame,surface,pet,now)
                    manager=character.behavior.manager
                    self.assertIn(manager.name,('idle','sitting'))
                    self.assertIs(manager.player.clip,character.assets.animations[manager.name])
                    self.assertIs(character.assets.animations['sitting'].frames[0],
                                  character.assets.animations['idle'].frames[0])
                    if state != State.IDLE:
                        bare=pygame.Surface(surface.get_size());bare.fill((0,0,0))
                        # Shared text/book effects must actually draw, not just select the clip.
                        manager.draw(bare,scale=6,center=(400,240),center_visible=True)
                        self.assertNotEqual(pygame.image.tobytes(surface,'RGB'),pygame.image.tobytes(bare,'RGB'))

    def test_celebration_keeps_equipped_cat_and_can_switch_mid_celebration(self):
        import pygame
        from deskbuddy.catmega_character import CatMegaCharacter
        from deskbuddy.behaviors import Companion
        from deskbuddy.paths import CATS
        character=CatMegaCharacter(Config(),CATS)
        pet=Companion(Config(),0);pet.avatar_id='black';pet.person_present=True
        pet.transition(State.CELEBRATION,0)
        character.previous_sessions=0;pet.sessions=1
        surface=pygame.Surface((800,480))
        for i in range(60):
            if i==40:pet.avatar_id='siamese'
            surface.fill((0,0,0))
            character.draw(pygame,surface,pet,i*.05)
            self.assertEqual(character.behavior.animation_name,'idle')
            self.assertEqual(character.avatar_id,pet.avatar_id)
            self.assertIs(character.behavior.manager.player.clip,character.assets.animations['idle'])
        self.assertEqual(character.behavior.celebration_choices,('idle',))

    def test_real_box_and_sleeping_poses_still_keep_original_art(self):
        import pygame
        from deskbuddy.catmega_character import CatMegaCharacter
        from deskbuddy.behaviors import Companion
        from deskbuddy.paths import CATS
        character=CatMegaCharacter(Config(),CATS)
        box=character.assets.animations['box'];sleep=character.assets.animations['sleeping']
        pet=Companion(Config(),0);pet.avatar_id='black'
        surface=pygame.Surface((800,480))
        for i in range(32):character.draw(pygame,surface,pet,i*.05)
        self.assertEqual(character.behavior.animation_name,'sleeping')
        self.assertIs(character.behavior.manager.player.clip,sleep)
        pet.avatar_id='white'
        character.draw(pygame,surface,pet,1.6)
        self.assertIs(character.behavior.manager.player.clip,sleep)
        pet.transition(State.IDLE,1.7)
        character.behavior.manager.play('box',restart=True)
        character.draw(pygame,surface,pet,1.7)
        self.assertIs(character.behavior.manager.player.clip,box)
