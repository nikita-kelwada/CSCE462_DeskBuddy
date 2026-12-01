import math
import unittest
from pathlib import Path
import tempfile
from types import SimpleNamespace
from unittest.mock import Mock, patch

from deskbuddy.audio import Audio
from deskbuddy.config import Config


class AudioTests(unittest.TestCase):
    def test_phone_reminder_uses_hiss_with_cat_backend(self):
        audio = Audio(enabled=False)
        audio.cat = Mock()
        audio.play('phone_reminder')
        audio.cat.play.assert_called_once_with('hiss')

    def test_local_pygame_phone_reminder_uses_the_hiss_generator(self):
        mixer = Mock()
        hiss = Mock(return_value=[.2, -.2, .1])
        with tempfile.TemporaryDirectory() as folder, \
                patch.dict('sys.modules', {'pygame': SimpleNamespace(mixer=mixer)}), \
                patch('deskbuddy.audio.ASSETS', Path(folder)), \
                patch.dict('deskbuddy.cat_sounds.SOUNDS', {'hiss': hiss}):
            audio = Audio(backend='pygame')
            hiss.assert_called_once_with()
            audio.play('phone_reminder')
            audio.sounds['phone_reminder'].play.assert_called_once_with()
            self.assertEqual(len(mixer.Sound.call_args_list[0].kwargs['buffer']), 6)
            audio.close()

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
