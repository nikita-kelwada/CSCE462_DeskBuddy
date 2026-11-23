"""Optional display tests: skipped when Pygame is not installed."""
import os
from pathlib import Path
import unittest

os.environ.setdefault('SDL_VIDEODRIVER', 'dummy')
os.environ.setdefault('SDL_AUDIODRIVER', 'dummy')
try:
    import pygame
except ImportError:
    pygame = None

from behaviors import Companion, State
from config import Config


@unittest.skipIf(pygame is None, 'Pygame is optional for headless/core tests')
class SpriteTests(unittest.TestCase):
    def setUp(self):
        from display import Display
        self.display = Display(Config(character_pack='assets/fluent_cat'))
        self.character = self.display.character

    def tearDown(self):
        self.display.close()

    def test_default_pack_loads_and_timing_loops(self):
        from sprite_character import SpriteCharacter
        self.assertIsInstance(self.character, SpriteCharacter)
        self.assertEqual(len(self.character.ends), 72)
        self.assertEqual(self.character.frame_index(0), 0)
        self.assertEqual(self.character.frame_index(self.character.ends[0]), 1)
        self.assertEqual(self.character.frame_index(self.character.duration - 0.00001), 71)
        self.assertEqual(self.character.frame_index(self.character.duration), 0)

    def test_all_states_render_cat_on_black(self):
        pet = Companion(Config(), 0)
        for i, state in enumerate(State):
            with self.subTest(state=state):
                pet.transition(state, i)
                self.display.render(pet, i + 0.3, '')
                self.assertEqual(tuple(self.display.screen.get_at((0, 0)))[:3], (0, 0, 0))
                center = self.display.screen.subsurface((220, 60, 360, 360))
                self.assertTrue(any(pygame.image.tobytes(center, 'RGB')))

    def test_missing_pack_retains_procedural_fallback(self):
        from display import Display, PlaceholderCharacter
        self.display.close()
        self.display = Display(Config(character_pack='assets/nonexistent'))
        self.assertIsInstance(self.display.character, PlaceholderCharacter)
