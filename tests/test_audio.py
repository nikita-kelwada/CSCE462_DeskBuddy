import math
import unittest
from unittest.mock import Mock

from deskbuddy.audio import Audio
from deskbuddy.config import Config


class AudioTests(unittest.TestCase):
    def test_volume_applies_to_every_tone_and_zero_mutes(self):
        audio = Audio(enabled=False)
        audio.sounds = {'tap': Mock(), 'greeting': Mock()}
        for volume in (0.7, 0):
            audio.set_volume(volume)
            self.assertEqual(audio.volume, volume)
            for sound in audio.sounds.values():
                sound.set_volume.assert_called_with(volume)

    def test_invalid_volume_is_rejected_without_changing_level(self):
        audio = Audio(enabled=False, volume=0.4)
        for volume in (-1, 1.1, True, None, '50', math.nan, math.inf):
            with self.subTest(volume=volume):
                with self.assertRaises(ValueError):
                    audio.set_volume(volume)
                self.assertEqual(audio.volume, 0.4)
                with self.assertRaises(ValueError):
                    Config(audio_volume=volume).validate()
