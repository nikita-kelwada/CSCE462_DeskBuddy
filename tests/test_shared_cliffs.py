import io
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, patch

from deskbuddy.config import load_config
from deskbuddy.sensors import MockSensors
from scripts.read_cliffs import main

PROFILE = Path(__file__).resolve().parents[1] / 'config/examples/shared-cliffs.json'


class SharedCliffTests(unittest.TestCase):
    def test_profile_represents_two_lines_and_requires_physical_verification(self):
        c = load_config(PROFILE)
        self.assertEqual(c.cliff_pins, {'front_pair':26, 'rear_pair':21})
        c.ultrasonic_echo_protected = True
        c.validate(sensors_only=True)
        c.footprint_verified = True
        with self.assertRaisesRegex(ValueError, 'independently trips'):
            c.validate(hardware=True)
        c.cliff_shared_verified = True
        c.validate(hardware=True)

    def test_mock_injection_uses_group_names(self):
        source = MockSensors(load_config(PROFILE))
        source.set(edge=True)
        self.assertEqual(source.read_cliffs(), {'front_pair':True, 'rear_pair':False})

    def test_cliff_diagnostic_only_opens_two_input_devices(self):
        devices = {26:MagicMock(), 21:MagicMock()}
        devices[26].pin.state = 0
        devices[21].pin.state = 1
        gpio = SimpleNamespace(DigitalInputDevice=MagicMock(side_effect=lambda pin, **kw: devices[pin]),
                               Motor=MagicMock(), DigitalOutputDevice=MagicMock())
        output = io.StringIO()
        with patch.dict('sys.modules', {'gpiozero':gpio}), patch('sys.stdout', output), \
                patch('scripts.read_cliffs.time.monotonic', side_effect=[0, 0, 2]), \
                patch('scripts.read_cliffs.time.sleep'):
            self.assertEqual(main(['--hardware', '--config', str(PROFILE), '--duration', '1']), 0)
        self.assertIn("raw_gpio={'front_pair': 0, 'rear_pair': 1}", output.getvalue())
        self.assertEqual(gpio.DigitalInputDevice.call_count, 2)
        gpio.Motor.assert_not_called()
        gpio.DigitalOutputDevice.assert_not_called()
        for device in devices.values():
            device.close.assert_called_once()
