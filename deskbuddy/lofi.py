"""Lofi: focus music on the robot's own speaker (2026-12-01).

Plays the audio files in `lofi_dir` (assets/lofi by default), shuffled, one after another,
only during unpaused focus. It stops at breaks, pauses and idle, and pauses (then resumes the
same track) whenever the cat makes a sound. Uses
ffplay through PipeWire, so the cat sounds (aplay) still play over the music.

No internet stream: the earlier Lilo-Fi web stream needed another site's private signing key
and stalled ("Lilo-Fi stream stalled"). Put royalty-free tracks (mp3/ogg/wav/flac/m4a) in the
folder; see assets/lofi/README.md.
"""
import logging
import os
from pathlib import Path
import random
import shutil
import signal
import subprocess
import time

from .paths import ROOT

log = logging.getLogger(__name__)
TRACK_TYPES = {'.mp3', '.ogg', '.oga', '.wav', '.flac', '.m4a', '.opus'}


class LofiPlayer:
    def __init__(self, config, *, popen=subprocess.Popen, player=None):
        self.config = config
        folder = Path(config.lofi_dir)
        self.folder = folder if folder.is_absolute() else ROOT / folder
        self.popen = popen
        self.player = player if player is not None else shutil.which('ffplay')
        self.enabled = True          # the website switch
        self.mode = 'auto'           # auto during focus, or user controlled
        self.proc = None
        self.paused = False          # frozen while the cat makes a sound
        self.track = None
        self.queue = []
        self.error = None
        self.sink_set = False        # PipeWire output raised to 100% once (see _full_sink)
        self.gain = None             # gain the current track was started with
        self.offset = 0.0            # where in the track it was started (s)
        self.started = self.paused_at = 0.0
        self.paused_total = 0.0

    def tracks(self):
        if not self.folder.is_dir():
            return []
        return sorted(p for p in self.folder.iterdir() if p.is_file() and p.suffix.lower() in TRACK_TYPES)

    @property
    def playing(self):
        return self.proc is not None and self.proc.poll() is None

    def update(self, should_play, *, quiet=False):
        """Call every control tick: start/continue the playlist while should_play (unpaused focus),
        else stop. quiet=True (a cat sound is playing) pauses the track; it resumes where it was."""
        if not self.enabled or self.mode == 'stopped' or (self.mode == 'auto' and not should_play):
            self.stop()
            return
        if self.mode == 'paused':
            if self.playing and not self.paused:
                self._signal(signal.SIGSTOP)
                self.paused, self.paused_at = True, time.monotonic()
            return
        if quiet:
            if self.playing and not self.paused:
                self._signal(signal.SIGSTOP)
                self.paused, self.paused_at = True, time.monotonic()
            return
        if self.paused:
            self._signal(signal.SIGCONT)
            self.paused = False
            self.paused_total += time.monotonic() - self.paused_at
        if self.playing:
            if self.gain is not None and abs(self.target_gain() - self.gain) > 0.005:
                # web volume slider moved: same track, same spot, new level
                track, at = self.track, self.position()
                self.stop()
                self._play(track, at)
            return
        self._next()

    @property
    def audible(self):
        """Music is actually coming out of the speaker right now."""
        return self.playing and not self.paused

    def target_gain(self):
        """Lofi plays a bit under the web app's volume slider (audio_volume): lofi_volume x that."""
        return max(0.0, min(1.0, self.config.audio_volume * self.config.lofi_volume))

    def position(self):
        return self.offset + time.monotonic() - self.started - self.paused_total

    def _signal(self, sig):
        try:
            self.proc.send_signal(sig)
        except (OSError, AttributeError):
            pass

    def _next(self):
        if self.player is None:
            self.error = 'ffplay is not installed'
            return
        if not self.queue:
            self.queue = self.tracks()
            random.shuffle(self.queue)
            if not self.queue:
                self.error = f'No lofi tracks in {self.folder}'
                self.track = None
                return
        self._play(self.queue.pop(), 0.0)

    def _play(self, track, offset):
        self.track = track
        self._full_sink()
        self.gain = self.target_gain()
        # Full player volume; the gain follows the web volume slider (see target_gain).
        cmd = [self.player, '-nodisp', '-autoexit', '-loglevel', 'quiet', '-volume', '100',
               '-af', f'volume={self.gain:.3f}']
        if offset > 0.5:
            cmd += ['-ss', f'{offset:.1f}']
        cmd.append(str(track))
        self.offset, self.started, self.paused_total = offset, time.monotonic(), 0.0
        try:
            self.proc = self.popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                   stderr=subprocess.DEVNULL, env=self._env())
            self.error = None
            log.info('Lofi: %s', self.track.name)
        except OSError as exc:
            self.proc, self.error = None, f'Could not start lofi: {exc}'

    def _full_sink(self):
        """2026-12-01: lofi was inaudible: PipeWire's output sat at 36% (cubic: ~-27 dB) on top of the
        player volume. Only lofi goes through PipeWire (the cat sounds use aplay straight to the
        hardware), so setting it to 100% once leaves the cat sounds unchanged."""
        if self.sink_set:
            return
        self.sink_set = True
        wpctl = shutil.which('wpctl')
        if wpctl:
            try:
                subprocess.run([wpctl, 'set-volume', '@DEFAULT_AUDIO_SINK@', '1.0'], env=self._env(),
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=3)
            except (OSError, subprocess.SubprocessError):
                pass

    @staticmethod
    def _env():
        env = dict(os.environ)
        env.setdefault('XDG_RUNTIME_DIR', f'/run/user/{os.getuid()}')   # PipeWire lives in the user session
        # Bigger audio buffer (~0.1 s): the phone detector keeps the CPU busy and a small buffer ran
        # dry for a moment now and then = crackle/static (2026-12-01). Latency doesn't matter for music.
        env.setdefault('PIPEWIRE_LATENCY', '4096/48000')
        env.setdefault('PULSE_LATENCY_MSEC', '120')
        return env

    def stop(self):
        if self.proc is not None:
            if self.paused:
                self._signal(signal.SIGCONT)        # a stopped process can't handle SIGTERM
                self.paused = False
            if self.proc.poll() is None:
                self.proc.terminate()
                try:
                    self.proc.wait(timeout=1)
                except subprocess.TimeoutExpired:
                    self.proc.kill()
            self.proc = None

    def skip(self):
        current = self.track
        self.stop()
        if current is not None:
            self.queue = [track for track in self.queue if track != current]
            if not self.queue:
                self.queue = [track for track in self.tracks() if track != current]
                random.shuffle(self.queue)
        self._next()

    def status(self):
        files = self.tracks()
        return {'enabled': self.enabled, 'playing': self.playing and not self.paused,
                'mode': self.mode, 'volume': self.config.lofi_volume,
                'track': self.track.stem if self.playing and self.track else None,
                'tracks': len(files), 'folder': str(self.folder.relative_to(ROOT)
                                                    if self.folder.is_relative_to(ROOT) else self.folder),
                'error': self.error if not files or self.player is None else None}

    def close(self):
        self.stop()
