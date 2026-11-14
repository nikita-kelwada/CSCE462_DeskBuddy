"""Short generated tones; no external assets. Optional WAV overrides in assets/."""
from array import array
import logging
import math
from pathlib import Path

log = logging.getLogger(__name__)


class Audio:
    def __init__(self, enabled=True):
        self.pygame = None
        self.sounds = {}
        if not enabled:
            return
        try:
            import pygame
            pygame.mixer.init(frequency=22050, size=-16, channels=1, buffer=512)
            self.pygame = pygame
            patterns = {'greeting': (523, 659), 'notification': (880, 660, 880),
                        'celebration': (523, 659, 784, 1047), 'tap': (740,)}
            for name, notes in patterns.items():
                path = Path(__file__).parent / 'assets' / f'{name}.wav'
                if path.exists():
                    self.sounds[name] = pygame.mixer.Sound(str(path))
                    continue
                pcm = array('h')
                count = int(22050 * 0.09)
                for frequency in notes:
                    for i in range(count):
                        envelope = min(1.0, i / 120, (count - i) / 180)
                        pcm.append(int(5000 * envelope * math.sin(math.tau * frequency * i / 22050)))
                # SDL mixer signed 16-bit samples use native byte order.
                self.sounds[name] = pygame.mixer.Sound(buffer=pcm.tobytes())
        except Exception:
            log.warning('Audio unavailable; continuing silently', exc_info=True)
            self.pygame = None

    def play(self, name):
        log.info('Sound: %s', name)
        if self.pygame is not None and name in self.sounds:
            self.sounds[name].play()

    def close(self):
        if self.pygame is not None:
            self.pygame.mixer.quit()
