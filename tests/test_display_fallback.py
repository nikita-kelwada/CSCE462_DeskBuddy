"""Keep display fallback coverage after removing the unused legacy atlas renderer."""
import os
import unittest

os.environ.setdefault('SDL_VIDEODRIVER','dummy')
os.environ.setdefault('SDL_AUDIODRIVER','dummy')
try:
    import pygame
except ImportError:
    pygame=None

from deskbuddy.behaviors import Companion, State
from deskbuddy.config import Config


@unittest.skipIf(pygame is None,'Pygame is optional for headless/core tests')
class DisplayFallbackTests(unittest.TestCase):
    def test_missing_pack_retains_procedural_fallback_and_all_states_render(self):
        from deskbuddy.display import Display, PlaceholderCharacter
        config=Config(character_pack='assets/nonexistent')
        display=Display(config)
        try:
            self.assertIsInstance(display.character,PlaceholderCharacter)
            pet=Companion(config,0)
            for i,state in enumerate(State):
                pet.transition(state,i)
                display.render(pet,i+.3,'')
                self.assertEqual(tuple(display.screen.get_at((0,0)))[:3],(0,0,0))
                self.assertTrue(any(pygame.image.tobytes(display.canvas,'RGB')))
        finally:
            display.close()
