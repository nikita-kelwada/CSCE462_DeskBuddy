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
    audio_volume: float = 0.35
    task_xp: int = 20  # configurable display-event amounts, not a persistent XP ledger
    habit_xp: int = 15
    focus_seconds: float = 25 * 60
    break_seconds: float = 5 * 60
    greeting_seconds: float = 2
    celebration_seconds: float = 3
    sleep_seconds: float = 60
    attention_grace_seconds: float = 15
    attention_nudge_seconds: float = 60
    autonomy_enabled: bool = False
    auto_turn_seconds: float = 0.6
    auto_turn_speed: float = 0.12
    auto_turn_cooldown: float = 15
    width: int = 800
    height: int = 480
    fps: int = 30
    character_pack: str = 'CatMegaFree'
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
    face_cascade_path: str = ''  # optional system OpenCV cascade path override
    motor_backend: str = 'unconfigured'  # gpiozero_two_input or l298n_shared_enable
    motor_enable_pin: int | None = None  # one shared ENA/ENB line, not two GPIO devices
    left_pins: list = field(default_factory=list)
    right_pins: list = field(default_factory=list)
    invert_left: bool = False
    invert_right: bool = False
    cliff_pins: dict = field(default_factory=dict)
    cliff_shared_lines: bool = False  # each named GPIO can represent a combined pair
    cliff_shared_verified: bool = False  # each member alone must trip its shared line
    cliff_pull_up: bool = True
    cliff_active_state: bool = True  # logical GPIO Zero .is_active means EDGE
    ir_pins: dict = field(default_factory=dict)  # optional digital obstacle sensors
    ir_pull_up: bool = True
    ir_active_state: bool = True  # logical .is_active means obstacle
    tap_pin: int | None = None
    tap_pull_up: bool = True
    tap_active_state: bool = True
    footprint_verified: bool = False  # sensors cover full swept footprint, including turns
    rear_verified: bool = False
    tof_backend: str = 'unconfigured'  # legacy name: vl53l0x, hcsr04, or plugin
    tof_factory: str = ''  # module:function, returns object with read_m(), close()
    tof_address: int = 0x29
    ultrasonic_trigger_pin: int | None = None
    ultrasonic_echo_pin: int | None = None
    ultrasonic_echo_protected: bool = False  # confirmed divider/level shifter on 5 V Echo
    ultrasonic_timeout: float = 0.04
    ultrasonic_min_interval: float = 0.06

    def validate(self, hardware=False, *, sensors_only=False):
        for name in ('task_xp','habit_xp'):
            if type(getattr(self,name)) is not int or not 1 <= getattr(self,name) <= 1_000_000:
                raise ValueError(f'{name} must be an integer from 1 to 1000000')
        if (isinstance(self.audio_volume, bool) or not isinstance(self.audio_volume, (int, float))
                or not math.isfinite(self.audio_volume) or not 0 <= self.audio_volume <= 1):
            raise ValueError('audio_volume must be in [0, 1]')
        positive = ('control_hz', 'safety_hz', 'sensor_hz', 'camera_hz', 'sensor_timeout',
                    'camera_timeout', 'command_timeout', 'safe_settle', 'acceleration',
                    'focus_seconds', 'break_seconds', 'greeting_seconds',
                    'celebration_seconds', 'sleep_seconds', 'attention_grace_seconds',
                    'attention_nudge_seconds', 'auto_turn_seconds', 'auto_turn_cooldown',
                    'ultrasonic_timeout', 'ultrasonic_min_interval', 'width', 'height', 'fps')
        for name in positive:
            value = getattr(self, name)
            if isinstance(value, bool) or not isinstance(value, (float, int)) or not math.isfinite(value) or value <= 0:
                raise ValueError(f'{name} must be positive and finite')
        ranges = (self.min_range_m, self.near_m, self.far_m, self.max_range_m)
        if any(isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) for v in ranges):
            raise ValueError('Range thresholds must be finite numbers')
        if not 0 < self.min_range_m < self.near_m < self.far_m < self.max_range_m:
            raise ValueError('Require min_range < near < far < max_range')
        for name in ('forward_speed', 'reverse_speed', 'turn_speed', 'auto_turn_speed', 'smoothing', 'center_deadband'):
            value = getattr(self, name)
            if isinstance(value, bool) or not isinstance(value, (float, int)) or not math.isfinite(value) or not 0 < value <= 1:
                raise ValueError(f'{name} must be in (0, 1]')
        if self.auto_turn_seconds > 2:
            raise ValueError('Autonomous facing must be bounded to at most two seconds')
        if self.auto_turn_speed > min(self.turn_speed, self.forward_speed):
            raise ValueError('Autonomous turn speed must not exceed configured movement limits')
        for name in ('fullscreen', 'mirror', 'rotate_180', 'camera_flip', 'invert_left',
                     'invert_right', 'cliff_pull_up', 'cliff_active_state', 'tap_pull_up',
                     'tap_active_state', 'footprint_verified', 'rear_verified',
                     'ir_pull_up', 'ir_active_state', 'autonomy_enabled', 'ultrasonic_echo_protected',
                     'cliff_shared_lines', 'cliff_shared_verified'):
            if type(getattr(self, name)) is not bool:
                raise ValueError(f'{name} must be a JSON boolean')
        for name in ('width', 'height', 'fps', 'camera_width', 'camera_height',
                     'camera_index', 'offset_x', 'offset_y'):
            if type(getattr(self, name)) is not int:
                raise ValueError(f'{name} must be an integer')
        if not isinstance(self.character_pack, str):
            raise ValueError('character_pack must be a path string')
        if not isinstance(self.face_cascade_path, str):
            raise ValueError('face_cascade_path must be a path string')
        for name in ('cliff_pins', 'ir_pins'):
            pins = getattr(self, name)
            if not isinstance(pins, dict) or any(not isinstance(key, str) or not key for key in pins):
                raise ValueError(f'{name} must map sensor names to GPIO numbers')
        if self.camera_backend not in ('usb', 'picamera2'):
            raise ValueError('Unknown camera backend')
        if self.camera_width < 64 or self.camera_height < 128:
            raise ValueError('HOG requires images at least 64x128')
        if self.ultrasonic_timeout > self.sensor_timeout:
            raise ValueError('ultrasonic_timeout must not exceed sensor_timeout')
        if self.ultrasonic_min_interval < 0.06:
            raise ValueError('Allow at least 60 ms between ultrasonic triggers')
        if hardware:
            if self.motor_backend not in ('gpiozero_two_input', 'l298n_shared_enable'):
                raise ValueError('Confirm a compatible two-input PWM motor driver in config')
            if (not isinstance(self.left_pins, list) or not isinstance(self.right_pins, list)
                    or len(self.left_pins) != 2 or len(self.right_pins) != 2):
                raise ValueError('Configure both motor pin pairs')
            if self.motor_backend == 'l298n_shared_enable' and self.motor_enable_pin is None:
                raise ValueError('Configure the shared L298N ENA/ENB motor_enable_pin')
            if not self.cliff_pins or not self.footprint_verified:
                raise ValueError('Configure cliff sensors and verify full swept footprint coverage')
            if self.cliff_shared_lines and not self.cliff_shared_verified:
                raise ValueError('Verify each cliff sensor independently trips its shared line before driving')
        if hardware or sensors_only:
            if not self.cliff_pins:
                raise ValueError('Configure cliff sensor inputs')
            if self.tof_backend not in ('vl53l0x', 'hcsr04', 'plugin'):
                raise ValueError('Select a confirmed range backend (vl53l0x, hcsr04, or plugin)')
            if self.tof_backend == 'plugin' and ':' not in self.tof_factory:
                raise ValueError('tof_factory must be module:function')
            pins = list(self.cliff_pins.values()) + list(self.ir_pins.values())
            if hardware:
                pins += self.left_pins + self.right_pins
                if self.motor_enable_pin is not None:
                    pins.append(self.motor_enable_pin)
            if self.tof_backend == 'hcsr04':
                if not self.ultrasonic_echo_protected:
                    raise ValueError('Confirm HC-SR04 Echo voltage protection before GPIO access')
                pins += [self.ultrasonic_trigger_pin, self.ultrasonic_echo_pin]
            if self.tap_pin is not None:
                pins.append(self.tap_pin)
            if any(type(p) is not int or not 0 <= p <= 27 for p in pins) or len(set(pins)) != len(pins):
                raise ValueError('Pins must be unique BCM GPIO numbers 0..27; represent a shared pair as one named input')


def load_config(path=None):
    data = {} if path is None else json.loads(__import__('pathlib').Path(path).read_text())
    if not isinstance(data, dict):
        raise ValueError('Configuration must be a JSON object')
    unknown = set(data) - {f.name for f in fields(Config)}
    if unknown:
        raise ValueError(f'Unknown configuration keys: {sorted(unknown)}')
    config = Config(**data)
    config.validate()
    return config
