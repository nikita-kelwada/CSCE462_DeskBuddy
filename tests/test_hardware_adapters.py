from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, patch

from deskbuddy.config import Config
from deskbuddy.motors import GPIOZeroDriver, Motion, STOP
from deskbuddy.sensors import HardwareSensors, HCSR04Range


class HardwareAdapterTests(unittest.TestCase):
    def test_l298_shared_enable_is_one_gate_and_is_low_on_stop(self):
        left, right, enable = MagicMock(), MagicMock(), MagicMock()
        events = []
        enable.off.side_effect = lambda: events.append('disable')
        enable.on.side_effect = lambda: events.append('enable')
        left.forward.side_effect = lambda value: events.append('left')
        right.forward.side_effect = lambda value: events.append('right')
        gpio = SimpleNamespace(Motor=MagicMock(side_effect=[left, right]),
                               DigitalOutputDevice=MagicMock(return_value=enable))
        with patch.dict('sys.modules', {'gpiozero': gpio}):
            driver = GPIOZeroDriver(Config(motor_backend='l298n_shared_enable', motor_enable_pin=25,
                                           left_pins=[5, 6], right_pins=[13, 19]))
            gpio.DigitalOutputDevice.assert_called_once_with(25, initial_value=False)
            enable.on.assert_not_called()
            events.clear()
            driver.write(Motion(.2, .2))
            self.assertEqual(events, ['disable', 'left', 'right', 'enable'])
            events.clear()
            driver.write(STOP)
            self.assertEqual(events, ['disable'])
            driver.close()
            enable.close.assert_called_once()

    def test_l298_direction_failure_keeps_gate_disabled(self):
        left, right, enable = MagicMock(), MagicMock(), MagicMock()
        gpio = SimpleNamespace(Motor=MagicMock(side_effect=[left, right]),
                               DigitalOutputDevice=MagicMock(return_value=enable))
        with patch.dict('sys.modules', {'gpiozero': gpio}):
            driver = GPIOZeroDriver(Config(motor_backend='l298n_shared_enable', motor_enable_pin=25))
            left.forward.side_effect = OSError('failed direction output')
            with self.assertRaises(OSError):
                driver.write(Motion(.2, .2))
            enable.on.assert_not_called()
            right.stop.assert_called()
            driver.close()

    def test_l298_partial_initialization_closes_gate_and_first_motor(self):
        left, enable = MagicMock(), MagicMock()
        gpio = SimpleNamespace(Motor=MagicMock(side_effect=[left, OSError('second motor failed')]),
                               DigitalOutputDevice=MagicMock(return_value=enable))
        with patch.dict('sys.modules', {'gpiozero': gpio}):
            with self.assertRaises(OSError):
                GPIOZeroDriver(Config(motor_backend='l298n_shared_enable', motor_enable_pin=25))
        enable.on.assert_not_called()
        enable.off.assert_called()
        enable.close.assert_called_once()
        left.close.assert_called_once()

    def test_motor_inversion_and_stop_use_driver_interface(self):
        left,right=MagicMock(),MagicMock()
        gpio=SimpleNamespace(Motor=MagicMock(side_effect=[left,right]))
        with patch.dict('sys.modules',{'gpiozero':gpio}):
            driver=GPIOZeroDriver(Config(left_pins=[1,2],right_pins=[3,4],invert_left=True))
            driver.write(Motion(.2,-.15))
            left.backward.assert_called_with(.2)
            right.backward.assert_called_with(.15)
            driver.write(STOP)
            left.stop.assert_called()
            right.stop.assert_called()
            driver.close()
            left.close.assert_called_once()
            right.close.assert_called_once()

    def test_motor_write_failure_still_attempts_other_wheel(self):
        left,right=MagicMock(),MagicMock()
        gpio=SimpleNamespace(Motor=MagicMock(side_effect=[left,right]))
        with patch.dict('sys.modules',{'gpiozero':gpio}):
            driver=GPIOZeroDriver(Config(left_pins=[1,2],right_pins=[3,4]))
            left.forward.side_effect=OSError('disconnected')
            with self.assertRaises(OSError):
                driver.write(Motion(.1,.1))
            right.forward.assert_called_with(.1)
            driver.close()

    def test_cliff_and_ir_polarities_are_independent_and_resources_close(self):
        devices={1:MagicMock(is_active=False),2:MagicMock(is_active=False),3:MagicMock(is_active=False)}
        gpio=SimpleNamespace(DigitalInputDevice=MagicMock(side_effect=lambda pin,**kwargs:devices[pin]))
        range_source=MagicMock();range_source.read_m.return_value=.75
        module=SimpleNamespace(create=lambda config:range_source)
        config=Config(cliff_pins={'front_left':1},ir_pins={'front':2},tap_pin=3,
                      cliff_active_state=True,ir_active_state=False,tof_backend='plugin',tof_factory='my_range:create')
        with patch.dict('sys.modules',{'gpiozero':gpio}),patch('deskbuddy.sensors.importlib.import_module',return_value=module):
            sensors=HardwareSensors(config)
            self.assertEqual(sensors.read_cliffs(),{'front_left':False})
            self.assertEqual(sensors.read_ir(),{'front':True})
            devices[1].is_active=True;devices[2].is_active=True
            self.assertEqual(sensors.read_cliffs(),{'front_left':True})
            self.assertEqual(sensors.read_ir(),{'front':False})
            self.assertEqual(sensors.read_range(),.75)
            devices[3].when_activated()
            self.assertTrue(sensors.tap())
            self.assertFalse(sensors.tap())
            sensors.close()
            for device in devices.values():device.close.assert_called_once()
            range_source.close.assert_called_once()


class UltrasonicTests(unittest.TestCase):
    def setUp(self):
        self.trigger = MagicMock()
        self.echo = SimpleNamespace(
            is_active=False, pin=SimpleNamespace(state=False), close=MagicMock(),
            pin_factory=SimpleNamespace(ticks_diff=lambda later, earlier: later - earlier))
        self.gpio = SimpleNamespace(InputDevice=MagicMock(return_value=self.echo),
                                    DigitalOutputDevice=MagicMock(return_value=self.trigger))
        self.config = Config(tof_backend='hcsr04', ultrasonic_trigger_pin=16,
                             ultrasonic_echo_pin=20, ultrasonic_echo_protected=True)
        with patch.dict('sys.modules', {'gpiozero': self.gpio}):
            self.sensor = HCSR04Range(self.config)

    def tearDown(self):
        self.sensor.close()

    def pulse(self, duration):
        self.echo.pin.when_changed(10, True)
        self.echo.pin.when_changed(10 + duration, False)

    def test_fresh_echo_reports_metres_then_missing_echo_is_invalid(self):
        self.trigger.on.side_effect = lambda: self.pulse(.003)
        self.assertAlmostEqual(self.sensor.read_m(), .5145)
        self.trigger.on.side_effect = None
        self.assertIsNone(self.sensor.read_m(), 'never reuse a previous good distance')
        self.assertIsNone(self.sensor.width)
        self.assertFalse(self.sensor.listening)

    def test_stuck_high_never_triggers(self):
        self.echo.is_active = True
        self.assertIsNone(self.sensor.read_m())
        self.trigger.on.assert_not_called()

    def test_falling_edge_without_rise_and_late_echo_are_rejected(self):
        self.trigger.on.side_effect = lambda: self.echo.pin.when_changed(10, False)
        self.assertIsNone(self.sensor.read_m())
        self.pulse(.003)  # a late echo outside the acquisition window
        self.assertIsNone(self.sensor.width)

    def test_short_long_and_nonfinite_echo_are_invalid(self):
        for duration in (.00001, .02, float('nan')):
            self.trigger.on.side_effect = lambda d=duration: self.pulse(d)
            self.assertIsNone(self.sensor.read_m())

    def test_trigger_error_lowers_output_and_disarms_capture(self):
        self.trigger.on.side_effect = OSError('trigger failed')
        with self.assertRaises(OSError):
            self.sensor.read_m()
        self.trigger.off.assert_called()
        self.assertFalse(self.sensor.listening)

    def test_sensor_only_validation_requires_safe_echo_and_unique_cliffs(self):
        self.config.cliff_pins = {'front_left':26, 'front_right':26}
        with self.assertRaisesRegex(ValueError, 'unique BCM'):
            self.config.validate(sensors_only=True)
        self.config.cliff_pins = {'front_left':26, 'rear_left':21}
        self.config.ultrasonic_echo_protected = False
        with self.assertRaisesRegex(ValueError, 'Echo voltage protection'):
            HardwareSensors(self.config)
        self.config.ultrasonic_echo_protected = True
        self.config.validate(sensors_only=True)  # no footprint claim needed for read-only checks
        with self.assertRaises(ValueError):
            self.config.validate(hardware=True)

    def test_full_config_rejects_enable_pin_colliding_with_cliff(self):
        c = Config(motor_backend='l298n_shared_enable', left_pins=[5, 6], right_pins=[13, 19],
                   motor_enable_pin=25, cliff_pins={'front':25}, footprint_verified=True,
                   tof_backend='hcsr04', ultrasonic_trigger_pin=16, ultrasonic_echo_pin=20,
                   ultrasonic_echo_protected=True)
        with self.assertRaisesRegex(ValueError, 'unique BCM'):
            c.validate(hardware=True)
        c.cliff_pins = {'front':26, 'rear':21}
        c.validate(hardware=True)


class PersonModelTests(unittest.TestCase):
    def test_nanodet_person_model_loads_and_ignores_a_blank_frame(self):
        try:
            import cv2  # noqa: F401
            import numpy as np
        except ImportError:
            self.skipTest('OpenCV not installed')
        from deskbuddy.config import load_config
        from deskbuddy.hardware import PersonDetector
        config = load_config(str(Path(__file__).resolve().parents[1] / 'config.deskbuddy.json'))
        self.assertEqual(config.vision_backend, 'person')
        detector = PersonDetector(config)
        self.assertIsNotNone(detector.person)
        self.assertIsNone(detector.detect(np.zeros((360, 640, 3), np.uint8)))
        self.assertFalse(detector.face_seen)
