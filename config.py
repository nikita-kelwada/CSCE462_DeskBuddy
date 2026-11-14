"""All tuning and hardware choices. Pins are BCM numbers; None means unconfigured."""
from dataclasses import dataclass, field, fields
import json
import math


@dataclass
class Config:
    control_hz: float = 30
    safety_hz: float = 100
    sensor_hz: float = 20
    camera_hz: float = 4
    sensor_timeout: float = 0.35
    camera_timeout: float = 1.0
    command_timeout: float = 0.25
    safe_settle: float = 0.5
    near_m: float = 0.45
    far_m: float = 0.70
    min_range_m: float = 0.03
    max_range_m: float = 2.0
    forward_speed: float = 0.25
    reverse_speed: float = 0.18
    turn_speed: float = 0.20
    acceleration: float = 0.6
    center_deadband: float = 0.18
    smoothing: float = 0.4
    focus_seconds: float = 25 * 60
    break_seconds: float = 5 * 60
    greeting_seconds: float = 2
    celebration_seconds: float = 3
    sleep_seconds: float = 60
    width: int = 800
    height: int = 480
    fps: int = 30
    fullscreen: bool = False
    mirror: bool = False
    rotate_180: bool = False
    offset_x: int = 0
    offset_y: int = 0
    camera_backend: str = 'usb'  # usb or picamera2
    camera_index: int = 0
    camera_width: int = 320
    camera_height: int = 240
    camera_flip: bool = False
    motor_backend: str = 'unconfigured'  # gpiozero_two_input only after driver confirmation
    left_pins: list = field(default_factory=list)
    right_pins: list = field(default_factory=list)
    invert_left: bool = False
    invert_right: bool = False
    cliff_pins: dict = field(default_factory=dict)
    cliff_pull_up: bool = True
    cliff_active_state: bool = True  # logical GPIO Zero .is_active means EDGE
    tap_pin: int | None = None
    tap_pull_up: bool = True
    tap_active_state: bool = True
    footprint_verified: bool = False  # sensors cover full swept footprint, including turns
    rear_verified: bool = False
    tof_backend: str = 'unconfigured'  # vl53l0x or plugin
    tof_factory: str = ''  # module:function, returns object with read_m(), close()
    tof_address: int = 0x29

    def validate(self, hardware=False):
        positive = ('control_hz', 'safety_hz', 'sensor_hz', 'camera_hz', 'sensor_timeout',
                    'camera_timeout', 'command_timeout', 'safe_settle', 'acceleration',
                    'focus_seconds', 'break_seconds', 'greeting_seconds',
                    'celebration_seconds', 'sleep_seconds', 'width', 'height', 'fps')
        for name in positive:
            value = getattr(self, name)
            if not math.isfinite(value) or value <= 0:
                raise ValueError(f'{name} must be positive and finite')
        if not 0 < self.min_range_m < self.near_m < self.far_m < self.max_range_m:
            raise ValueError('Require min_range < near < far < max_range')
        for name in ('forward_speed', 'reverse_speed', 'turn_speed', 'smoothing', 'center_deadband'):
            if not 0 < getattr(self, name) <= 1:
                raise ValueError(f'{name} must be in (0, 1]')
        for name in ('fullscreen', 'mirror', 'rotate_180', 'camera_flip', 'invert_left',
                     'invert_right', 'cliff_pull_up', 'cliff_active_state', 'tap_pull_up',
                     'tap_active_state', 'footprint_verified', 'rear_verified'):
            if type(getattr(self, name)) is not bool:
                raise ValueError(f'{name} must be a JSON boolean')
        for name in ('width', 'height', 'fps', 'camera_width', 'camera_height',
                     'camera_index', 'offset_x', 'offset_y'):
            if type(getattr(self, name)) is not int:
                raise ValueError(f'{name} must be an integer')
        if self.camera_backend not in ('usb', 'picamera2'):
            raise ValueError('Unknown camera backend')
        if self.camera_width < 64 or self.camera_height < 128:
            raise ValueError('HOG requires images at least 64x128')
        if hardware:
            if self.motor_backend != 'gpiozero_two_input':
                raise ValueError('Confirm a compatible two-input PWM motor driver in config')
            if len(self.left_pins) != 2 or len(self.right_pins) != 2:
                raise ValueError('Configure both motor pin pairs')
            if not self.cliff_pins or not self.footprint_verified:
                raise ValueError('Configure cliff sensors and verify full swept footprint coverage')
            if self.tof_backend not in ('vl53l0x', 'plugin'):
                raise ValueError('Select a confirmed ToF backend')
            if self.tof_backend == 'plugin' and ':' not in self.tof_factory:
                raise ValueError('tof_factory must be module:function')
            pins = self.left_pins + self.right_pins + list(self.cliff_pins.values())
            if self.tap_pin is not None:
                pins.append(self.tap_pin)
            if any(type(p) is not int or not 0 <= p <= 27 for p in pins) or len(set(pins)) != len(pins):
                raise ValueError('Pins must be unique BCM GPIO numbers 0..27')


def load_config(path=None):
    data = {} if path is None else json.loads(__import__('pathlib').Path(path).read_text())
    unknown = set(data) - {f.name for f in fields(Config)}
    if unknown:
        raise ValueError(f'Unknown configuration keys: {sorted(unknown)}')
    config = Config(**data)
    config.validate()
    return config
