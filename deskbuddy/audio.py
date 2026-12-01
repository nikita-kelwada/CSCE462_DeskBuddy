"""Companion sound events.

backend 'pygame': short generated tones (original; works in simulation).
backend 'cat':    synthesized cat sounds from deskbuddy.cat_sounds through aplay,
                  the setup tested on the robot's speaker. Drop real recordings in assets/cat_sounds/.
"""
from array import array
import logging
import math
from .paths import ASSETS
import threading

log = logging.getLogger(__name__)

# companion event -> cat sound
CAT_SOUNDS = {'phone_reminder': 'hiss', 'greeting': 'trill', 'notification': 'meow_ask', 'celebration': 'meow', 'tap': 'trill',
              'break_alert': 'mew', 'break_over': 'meow', 'purr': 'purr', 'excited': 'meow',
              'surprised': 'meow_ask', 'found': 'trill', 'reached': 'mew', 'edge': 'hiss', 'error': 'error',
              'focus_ready': 'meow_ask'}
TONES = {'phone_reminder': (), 'greeting': (523, 659), 'notification': (880, 660, 880), 'celebration': (523, 659, 784, 1047),
         'tap': (740,), 'break_alert': (988, 784), 'break_over': (659, 523), 'purr': (196, 220, 196),
         'excited': (784, 988, 1175), 'surprised': (440, 880), 'found': (587, 880), 'reached': (880, 1175),
         'edge': (330, 247), 'error': (400, 300), 'focus_ready': (523, 659, 880)}


class Audio:
    def __init__(self, enabled=True, volume=0.35, backend='pygame', device=''):
        self.pygame = None
        self.cat = None
        self.sounds = {}
        self.backend = backend
        self.volume = float(volume)
        if not enabled:
            self.set_volume(volume)
            
            return
        if backend == 'cat':
            try:
                from . import cat_sounds
                cat_sounds.AUDIO_OUT = device or None
                self.cat = cat_sounds
                self.set_volume(volume)
                # Rendering the WAVs takes a few seconds the first time; don't block startup.
                threading.Thread(target=self._preload, name='sound-preload', daemon=True).start()
            except Exception:
                log.warning('Cat sounds unavailable; continuing silently', exc_info=True)
                self.cat = None
            return
        self.set_volume(volume)
        try:
            import pygame
            pygame.mixer.init(frequency=22050, size=-16, channels=1, buffer=512)
            self.pygame = pygame
            for name, notes in TONES.items():
                path = ASSETS / 'cat_sounds' / 'hiss.wav' if name == 'phone_reminder' else ASSETS / f'{name}.wav'
                if path.exists():
                    self.sounds[name] = pygame.mixer.Sound(str(path))
                    continue
                pcm = array('h')
                if name == 'phone_reminder':
                    from .cat_sounds import SOUNDS
                    pcm.extend(int(5000 * sample) for sample in SOUNDS['hiss']())
                    self.sounds[name] = pygame.mixer.Sound(buffer=pcm.tobytes())
                    continue
                count = int(22050 * 0.09)
                for frequency in notes:
                    for i in range(count):
                        envelope = min(1.0, i / 120, (count - i) / 180)
                        pcm.append(int(5000 * envelope * math.sin(math.tau * frequency * i / 22050)))
                # SDL mixer signed 16-bit samples use native byte order.
                self.sounds[name] = pygame.mixer.Sound(buffer=pcm.tobytes())
            self.set_volume(self.volume)
        except Exception:
            log.warning('Audio unavailable; continuing silently', exc_info=True)
            self.pygame = None

    def _preload(self):
        try:
            self.cat.preload()
        except Exception:
            log.warning('Cat sound preload failed', exc_info=True)

    @property
    def available(self):
        return self.pygame is not None or self.cat is not None

    def set_volume(self, volume):
        if (isinstance(volume, bool) or not isinstance(volume, (int, float))
                or not math.isfinite(volume) or not 0 <= volume <= 1):
            raise ValueError('Volume must be a number from 0 to 1')
        self.volume = float(volume)
        if self.cat is not None:
            self.cat.VOLUME = max(0.05, self.volume)   # baked into the generated WAVs (cached per level)
        for sound in self.sounds.values():
            sound.set_volume(self.volume)

    def playing(self):
        """True while a sound is audible (the tap sensor ignores the speaker's own vibration)."""
        try:
            if self.cat is not None:
                return self.cat.playing()
            if self.pygame is not None:
                return bool(self.pygame.mixer.get_busy())
        except Exception:
            pass
        return False

    def play(self, name):
        log.info('Sound: %s', name)
        try:
            if self.cat is not None:
                if self.volume > 0 and name in CAT_SOUNDS:
                    self.cat.play(CAT_SOUNDS[name])
            elif self.pygame is not None and name in self.sounds:
                self.sounds[name].play()
        except Exception:
            log.warning('Sound %s failed', name, exc_info=True)

    def close(self):
        if self.cat is not None:
            self.cat.stop()
        if self.pygame is not None:
            self.pygame.mixer.quit()
