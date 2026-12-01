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
    phone_scan_hz: float = 0.0  # vision rate while the phone check runs (robot still, focus); 0 = camera_hz.
                                # Slower person tracking frees the CPU: an Emrecan check 7 s -> 5 s on a Pi 4
    vision_threads: int = 2     # OpenCV threads for all vision (leave at least one core for motors/sensors)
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
    deceleration: float = 0.0  # >0: normal slow-downs/stops ramp at this rate (per s); 0 = instant. Safety stops are always instant
    edge_reflex_seconds: float = 0.0  # front edge while driving forward: reverse at once, from the cliff interrupt
    edge_reflex_power: float = 0.8     # ...at this power (back edge while reversing: drive forward)
    edge_backoff_seconds: float = 0.0  # front edge: after the reflex keep reversing until a back edge, up to this long
    edge_forward_seconds: float = 0.0  # back edge: after the reflex keep moving forward this long in total
    edge_backoff_power: float = 0.7    # power for that move-off (0 seconds = reflex only)
    edge_hold_seconds: float = 0.0  # keep blocking toward an edge this long after the cliff sensor clears (flicker at the lip)
    center_deadband: float = 0.18
    smoothing: float = 0.4
    audio_volume: float = 0.35
    lofi_dir: str = 'assets/lofi'     # lofi focus music on the robot speaker (deskbuddy/lofi.py)
    lofi_volume: float = 0.85         # lofi plays at this fraction of the web volume slider (audio_volume)
    lofi_sound_gap: float = 1.5       # s of silence before and after a cat sound while lofi plays
    task_xp: int = 20  # configurable display-event amounts, not a persistent XP ledger
    habit_xp: int = 15
    focus_seconds: float = 25 * 60
    break_seconds: float = 5 * 60
    auto_advance_breaks: bool = False  # robot profile: countdown immediately, resume subsequent rounds
    greeting_seconds: float = 2
    celebration_seconds: float = 3
    sleep_seconds: float = 60
    attention_grace_seconds: float = 15
    attention_nudge_seconds: float = 60
    phone_score: float = 0.55
    phone_backend: str = 'nanodet'  # robot profile selects emrecan; old profiles remain compatible
    phone_model: str = 'assets/models/phone_usage_emrecan.onnx'
    phone_timeout: float = 8  # maximum age of a separately processed phone observation
    phone_grace_seconds: float = 8
    phone_miss_grace_seconds: float = 1.5
    phone_followup_seconds: float = 15
    phone_clear_seconds: float = 5
    phone_ack_seconds: float = 20
    phone_cooldown_seconds: float = 10
    phone_min_frames: int = 4
    phone_approach_seconds: float = 2
    autonomy_enabled: bool = False
    auto_turn_seconds: float = 0.6
    auto_turn_speed: float = 0.12
    auto_turn_cooldown: float = 15
    width: int = 800
    height: int = 480
    fps: int = 30
    character_pack: str = 'assets/cats'
    fullscreen: bool = True  # the LED/hologram screen fills the display; --windowed for a window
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
    # ---- DeskBuddy integration (values tuned with scripts/hardware/diagnostics.py) ----
    # Safety: 'latch' = any edge stops everything until reset (original behaviour).
    # 'directional' = an edge only blocks motion toward it, like diagnostics.py.
    cliff_mode: str = 'latch'
    auto_rearm: bool = False  # clear non-operator faults automatically once healthy
    # Companion behaviour
    away_seconds: float = 20  # no person for this long while idle -> waiting
    presence_range_m: float = 0.8  # something approaching inside this range = arrival
    focus_repeats: int = 1   # complete focus + break cycles per study plan
    focus_goal_seconds: float = 0  # 0 = cycle count; otherwise cover this goal with whole cycles
    presence_min_width: float = 0.12  # whole-body person boxes narrower than this (someone far across
                                      # the room, small false hits) don't count as 'at the desk'
    break_alert_seconds: float = 30  # repeat the break reminder sound for at most this long
    break_alert_interval: float = 1.5
    # Audio: 'pygame' tones, or 'cat' = synthesized cat sounds through aplay
    audio_backend: str = 'pygame'
    audio_device: str = ''  # aplay -D device for the cat backend, '' = system default
    # Vision: 'hog' (original), 'yunet' (face DNN + Haar fallbacks from diagnostics.py) or
    # 'person' (NanoDet-Plus whole-body person detector; YuNet only as a close-up fallback)
    vision_backend: str = 'hog'
    yunet_model: str = 'assets/models/face_detection_yunet_2023mar.onnx'
    yunet_score: float = 0.6
    person_model: str = 'assets/models/person_detection_nanodet_2022nov.onnx'
    person_score: float = 0.35    # NanoDet confidence needed for a person box (0.4 missed close/seated users)
    person_close_frac: float = 0.8  # a person box this wide (fraction of the frame) = arrived
    camera_rotate_180: bool = False
    camera_exposure_ev: float = 0.0
    # Tap: 'gpio' uses tap_pin (if set); 'mpu6050' reads the IMU over I2C bus 1
    tap_backend: str = 'gpio'
    mpu_address: int = 0x68
    tap_threshold: float = 0.35
    tap_max_threshold: float = 0.8
    # Motor driver extras for 'l298n_pwm_inputs'
    left_trim: float = 1.0
    right_trim: float = 1.0
    min_duty: float = 0.0  # wheel power below this stalls -> raised to it
    kick_seconds: float = 0.0  # full power when a wheel starts, to break static friction
    turn_invert: bool = False  # flip if the robot turns AWAY from the person
    # Following
    follow_enabled: bool = False  # start with Follow on (web app can toggle it)
    follow_target_m: float = 0.25
    follow_speed: float = 1.0
    face_close_frac: float = 0.45
    search_timeout: float = 20
    celebrate_wiggle: bool = True
    retreat_distance_m: float = 0.75   # next focus round starts: back away until this far from the user
    retreat_max_seconds: float = 4.0   # ...or for at most this long (or until a back edge stops it)

    def validate(self, hardware=False, *, sensors_only=False):
        for name in ('task_xp','habit_xp'):
            if type(getattr(self,name)) is not int or not 1 <= getattr(self,name) <= 1_000_000:
                raise ValueError(f'{name} must be an integer from 1 to 1000000')
        if (isinstance(self.lofi_sound_gap, bool) or not isinstance(self.lofi_sound_gap, (int, float))
                or not math.isfinite(self.lofi_sound_gap) or not 0 <= self.lofi_sound_gap <= 10):
            raise ValueError('lofi_sound_gap must be from 0 to 10 seconds')
        if (isinstance(self.lofi_volume, bool) or not isinstance(self.lofi_volume, (int, float))
                or not math.isfinite(self.lofi_volume) or not 0 <= self.lofi_volume <= 1):
            raise ValueError('lofi_volume must be from 0 to 1')
        if (isinstance(self.audio_volume, bool) or not isinstance(self.audio_volume, (int, float))
                or not math.isfinite(self.audio_volume) or not 0 <= self.audio_volume <= 1):
            raise ValueError('audio_volume must be in [0, 1]')
        positive = ('control_hz', 'safety_hz', 'sensor_hz', 'camera_hz', 'sensor_timeout',
                    'camera_timeout', 'phone_timeout', 'command_timeout', 'safe_settle', 'acceleration',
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
        # phone_grace_seconds may be 0 with phone_min_frames 1: remind on the first sighting (robot profile,
        # 2026-12-01: one Emrecan check takes ~6 s, so waiting for a second one felt far too slow)
        if (isinstance(self.phone_grace_seconds, bool) or not isinstance(self.phone_grace_seconds, (int, float))
                or not math.isfinite(self.phone_grace_seconds) or self.phone_grace_seconds < 0):
            raise ValueError('phone_grace_seconds must be zero or positive and finite')
        for name in ('phone_miss_grace_seconds','phone_followup_seconds',
                     'phone_clear_seconds','phone_ack_seconds','phone_cooldown_seconds','phone_approach_seconds'):
            value = getattr(self,name)
            if isinstance(value,bool) or not isinstance(value,(int,float)) or not math.isfinite(value) or value <= 0:
                raise ValueError(f'{name} must be positive and finite')
        if self.phone_approach_seconds > 3:
            raise ValueError('Phone check-in approach must be bounded to at most three seconds')
        if isinstance(self.phone_scan_hz, bool) or not isinstance(self.phone_scan_hz, (int, float)) or not 0 <= self.phone_scan_hz <= 30:
            raise ValueError('phone_scan_hz must be from 0 to 30 (0 = camera_hz)')
        if type(self.vision_threads) is not int or not 1 <= self.vision_threads <= 4:
            raise ValueError('vision_threads must be from 1 to 4')
        if type(self.phone_min_frames) is not int or not 1 <= self.phone_min_frames <= 100:
            raise ValueError('phone_min_frames must be from 1 to 100')
        if isinstance(self.phone_score,bool) or not isinstance(self.phone_score,(int,float)) or not math.isfinite(self.phone_score) or not 0 < self.phone_score <= 1:
            raise ValueError('phone_score must be in (0, 1]')
        if self.auto_turn_speed > min(self.turn_speed, self.forward_speed):
            raise ValueError('Autonomous turn speed must not exceed configured movement limits')
        for name in ('auto_advance_breaks', 'fullscreen', 'mirror', 'rotate_180', 'camera_flip', 'invert_left',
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
        choices = {'cliff_mode': ('latch', 'directional'), 'audio_backend': ('pygame', 'cat'),
                   'vision_backend': ('hog', 'yunet', 'person'), 'tap_backend': ('gpio', 'mpu6050'),
                   'phone_backend': ('nanodet', 'emrecan')}
        for name, allowed in choices.items():
            if getattr(self, name) not in allowed:
                raise ValueError(f'{name} must be one of {allowed}')
        if self.phone_backend == 'emrecan' and self.vision_backend != 'person':
            raise ValueError('Emrecan phone detection requires vision_backend="person"')
        for name in ('audio_device', 'yunet_model', 'person_model', 'phone_model'):
            if not isinstance(getattr(self, name), str):
                raise ValueError(f'{name} must be a string')
        for name in ('auto_rearm', 'camera_rotate_180', 'turn_invert', 'celebrate_wiggle', 'follow_enabled'):
            if type(getattr(self, name)) is not bool:
                raise ValueError(f'{name} must be a JSON boolean')
        for name in ('retreat_distance_m', 'retreat_max_seconds', 'away_seconds', 'presence_range_m', 'break_alert_seconds', 'break_alert_interval',
                     'tap_threshold', 'tap_max_threshold', 'follow_target_m', 'search_timeout'):
            value = getattr(self, name)
            if isinstance(value, bool) or not isinstance(value, (float, int)) or not math.isfinite(value) or value <= 0:
                raise ValueError(f'{name} must be positive and finite')
        for name, low, high in (('left_trim', 0, 1), ('right_trim', 0, 1), ('follow_speed', 0, 1),
                                ('yunet_score', 0, 1), ('face_close_frac', 0, 1),
                                ('person_score', 0, 1), ('person_close_frac', 0, 1),
                                ('presence_min_width', 0, 1)):
            value = getattr(self, name)
            if isinstance(value, bool) or not isinstance(value, (float, int)) or not low < value <= high:
                raise ValueError(f'{name} must be in ({low}, {high}]')
        if type(self.focus_repeats) is not int or not 1 <= self.focus_repeats <= 100:
            raise ValueError('focus_repeats must be a whole number from 1 to 100')
        if (isinstance(self.focus_goal_seconds, bool) or not isinstance(self.focus_goal_seconds, (int, float))
                or not math.isfinite(self.focus_goal_seconds) or not 0 <= self.focus_goal_seconds <= 86400):
            raise ValueError('Study time goal must be between 0 and 86400 seconds')
        if self.focus_goal_seconds and math.ceil(self.focus_goal_seconds / (self.focus_seconds + self.break_seconds)) > 100:
            raise ValueError('Study time goal needs more than 100 cycles')
        for name, high in (('min_duty', 0.95), ('kick_seconds', 0.5), ('deceleration', 100), ('edge_hold_seconds', 5), ('edge_reflex_seconds', 2), ('edge_reflex_power', 1), ('edge_backoff_seconds', 5), ('edge_forward_seconds', 5), ('edge_backoff_power', 1)):
            value = getattr(self, name)
            if isinstance(value, bool) or not isinstance(value, (float, int)) or not 0 <= value <= high:
                raise ValueError(f'{name} must be in [0, {high}]')
        if (isinstance(self.camera_exposure_ev, bool) or not isinstance(self.camera_exposure_ev, (int, float))
                or not -8 <= self.camera_exposure_ev <= 8):
            raise ValueError('camera_exposure_ev must be in [-8, 8]')
        if type(self.mpu_address) is not int or not 0 < self.mpu_address < 0x80:
            raise ValueError('mpu_address must be a 7-bit I2C address')
        if hardware:
            if self.motor_backend not in ('gpiozero_two_input', 'l298n_shared_enable', 'l298n_pwm_inputs'):
                raise ValueError('Confirm a compatible two-input PWM motor driver in config')
            if (not isinstance(self.left_pins, list) or not isinstance(self.right_pins, list)
                    or len(self.left_pins) != 2 or len(self.right_pins) != 2):
                raise ValueError('Configure both motor pin pairs')
            if self.motor_backend in ('l298n_shared_enable', 'l298n_pwm_inputs') and self.motor_enable_pin is None:
                raise ValueError('Configure the shared L298N ENA/ENB motor_enable_pin')
            if not self.cliff_pins or not self.footprint_verified:
                raise ValueError('Configure cliff sensors and verify full swept footprint coverage')
            if self.cliff_shared_lines and not self.cliff_shared_verified:
                raise ValueError('Verify each cliff sensor independently trips its shared line before driving')
        if hardware or sensors_only:
            if not self.cliff_pins:
                raise ValueError('Configure cliff sensor inputs')
            if self.tof_backend not in ('vl53l0x', 'hcsr04', 'hcsr04_gpiozero', 'plugin'):
                raise ValueError('Select a confirmed range backend (vl53l0x, hcsr04, hcsr04_gpiozero, or plugin)')
            if self.tof_backend == 'plugin' and ':' not in self.tof_factory:
                raise ValueError('tof_factory must be module:function')
            pins = list(self.cliff_pins.values()) + list(self.ir_pins.values())
            if hardware:
                pins += self.left_pins + self.right_pins
                if self.motor_enable_pin is not None:
                    pins.append(self.motor_enable_pin)
            if self.tof_backend in ('hcsr04', 'hcsr04_gpiozero'):
                if not self.ultrasonic_echo_protected:
                    raise ValueError('Confirm HC-SR04 Echo voltage protection before GPIO access')
                pins += [self.ultrasonic_trigger_pin, self.ultrasonic_echo_pin]
            if self.tap_pin is not None and self.tap_backend == 'gpio':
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
