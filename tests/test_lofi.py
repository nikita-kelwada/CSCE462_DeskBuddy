"""Lofi on the robot speaker (deskbuddy/lofi.py)."""
import signal
import tempfile
import unittest
from pathlib import Path

from deskbuddy.config import Config
from deskbuddy.lofi import LofiPlayer


class FakeProc:
    def __init__(self, cmd):
        self.cmd, self.signals, self.done, self.terminated = cmd, [], False, False

    def poll(self):
        return 0 if self.done or self.terminated else None

    def send_signal(self, sig):
        self.signals.append(sig)

    def terminate(self):
        self.terminated = True

    def wait(self, timeout=None):
        return 0

    def kill(self):
        self.terminated = True


class LofiPlayerTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        for name in ('a.mp3', 'b.ogg', 'notes.txt'):
            Path(self.dir.name, name).write_bytes(b'x')
        self.procs = []
        import deskbuddy.lofi as lofi_module
        self.addCleanup(setattr, lofi_module.shutil, 'which', lofi_module.shutil.which)
        lofi_module.shutil.which = lambda name: None               # don't touch the real PipeWire volume
        self.config = Config(lofi_dir=self.dir.name, lofi_volume=0.5, audio_volume=0.5)
        self.player = LofiPlayer(self.config, player='ffplay',
                                  popen=lambda cmd, **kw: self.procs.append(FakeProc(cmd)) or self.procs[-1])

    def tearDown(self):
        self.dir.cleanup()

    def test_plays_only_during_focus(self):
        self.player.update(False)
        self.assertEqual(self.procs, [])
        self.player.update(True)
        self.assertEqual(len(self.procs), 1)
        self.assertIn('volume=0.250', self.procs[0].cmd)          # half of the web volume (0.5 x 0.5)
        self.player.update(True)
        self.assertEqual(len(self.procs), 1)                      # keeps the same track going
        self.player.update(False)                                 # break / pause / idle
        self.assertTrue(self.procs[0].terminated)

    def test_pauses_while_the_cat_makes_a_sound_then_resumes(self):
        self.player.update(True)
        self.player.update(True, quiet=True)
        self.assertEqual(self.procs[0].signals, [signal.SIGSTOP])
        self.assertFalse(self.player.status()['playing'])
        self.player.update(True, quiet=True)
        self.assertEqual(self.procs[0].signals, [signal.SIGSTOP])  # paused once, not every tick
        self.player.update(True)
        self.assertEqual(self.procs[0].signals, [signal.SIGSTOP, signal.SIGCONT])
        self.assertEqual(len(self.procs), 1)                      # same track, not a new one

    def test_next_track_after_one_ends_and_only_audio_files(self):
        self.player.update(True)
        self.procs[0].done = True
        self.player.update(True)
        played = {Path(p.cmd[-1]).name for p in self.procs}
        self.assertEqual(played, {'a.mp3', 'b.ogg'})

    def test_follows_the_web_volume_slider_from_the_same_spot(self):
        self.player.update(True)
        first = self.procs[0]
        self.config.audio_volume = 1.0                            # slider turned up during focus
        self.player.update(True)
        self.assertTrue(first.terminated)
        self.assertEqual(len(self.procs), 2)
        self.assertIn('volume=0.500', self.procs[1].cmd)          # still a bit under the slider
        self.assertEqual(self.procs[1].cmd[-1], first.cmd[-1])    # same track
        self.player.update(True)
        self.assertEqual(len(self.procs), 2)                      # no restart without a change

    def test_switched_off_from_the_website(self):
        self.player.enabled = False
        self.player.update(True)
        self.assertEqual(self.procs, [])

    def test_no_tracks_reports_why(self):
        empty = tempfile.TemporaryDirectory()
        player = LofiPlayer(Config(lofi_dir=empty.name), player='ffplay', popen=lambda *a, **k: None)
        player.update(True)
        self.assertIn('No lofi tracks', player.status()['error'])
        empty.cleanup()

    def test_bad_volume_is_rejected(self):
        with self.assertRaises(ValueError):
            Config(lofi_volume=2).validate()


if __name__ == '__main__':
    unittest.main()


class LofiSilenceAroundCatSoundsTests(unittest.TestCase):
    """2026-12-01: cat sounds blended into the song. While lofi plays: pause, silence, cat sound,
    silence, then the music again."""
    def setUp(self):
        import time
        from deskbuddy.main import Application
        from deskbuddy.behaviors import State
        self.time, self.State = time, State
        self.app = Application(Config(focus_seconds=60, lofi_sound_gap=0.3), headless=True, mute=True)
        self.app.start()
        self.log = []
        app, log = self.app, self.log

        class FakeAudio:
            until = 0.0
            def play(self, name):
                log.append(('cat', name, time.monotonic()))
                FakeAudio.until = time.monotonic() + 0.2       # each cat sound lasts 0.2 s
            def playing(self):
                return time.monotonic() < FakeAudio.until
            def close(self):
                return True

        class FakeLofi:
            playing = audible = False
            def update(self, should_play, *, quiet=False):
                audible = should_play and not quiet
                if audible != self.audible:
                    log.append(('music', 'on' if audible else 'off', time.monotonic()))
                self.playing = should_play
                self.audible = audible
            def close(self):
                return True

        app.audio, app.lofi = FakeAudio(), FakeLofi()
        app.companion.transition(State.FOCUS, time.monotonic())
        self.tick(0.9)                     # focus-start sound + its silence before the music settles in
        self.log.clear()

    def tearDown(self):
        self.app.close()

    def tick(self, seconds):
        end = self.time.monotonic() + seconds
        while self.time.monotonic() < end:
            self.app.tick(self.time.monotonic())
            self.time.sleep(.01)

    def test_music_pauses_then_silence_then_cat_then_silence_then_music(self):
        self.assertTrue(self.app.lofi.audible)
        self.app.companion.sounds.append('tap')
        self.tick(1.2)
        kinds = [(kind, what) for kind, what, _ in self.log]
        self.assertEqual(kinds, [('music', 'off'), ('cat', 'tap'), ('music', 'on')])
        off, cat, on = (t for _, _, t in self.log)
        self.assertGreaterEqual(cat - off, 0.28)          # silence before the cat sound
        self.assertGreaterEqual(on - (cat + 0.2), 0.28)    # silence after it, before the music returns

    def test_without_music_the_cat_sound_plays_at_once(self):
        self.app.lofi.update(False)
        self.log.clear()
        start = self.time.monotonic()
        self.app.companion.sounds.append('tap')
        self.tick(0.1)
        self.assertEqual(self.log[0][:2], ('cat', 'tap'))
        self.assertLess(self.log[0][2] - start, 0.08)
