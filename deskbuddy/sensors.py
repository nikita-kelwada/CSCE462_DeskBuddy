"""Model-specific range access is isolated; no hardware imports in mock mode."""
from dataclasses import dataclass
import importlib
import logging
import math
import threading
import time

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class SensorReading:
    distance_m: float | None = None
    timestamp: float = 0.0
    valid: bool = False


class MockSensors:
    def __init__(self, config=None):
        self.lock = threading.Lock()
        self.distance_m = 0.9
        self.edges = {'front_left': False, 'front_right': False, 'rear_left': False, 'rear_right': False}
        if config is not None and config.cliff_pins:
            self.edges = dict.fromkeys(config.cliff_pins, False)
        self.obstacles = {'front_left': False, 'front_right': False}
        self.failed = False
        self.tap_pending = False
        self.pending_groups = []
        self.on_edge = None  # same hook as HardwareSensors; unused in simulation

    def read_range(self):
        with self.lock:
            return None if self.failed else self.distance_m

    def read_cliffs(self):
        with self.lock:
            return {k: None if self.failed else v for k, v in self.edges.items()}

    def tap(self):
        with self.lock:
            result, self.tap_pending = self.tap_pending, False
            return result

    def tap_groups(self):
        """Finished tap groups since the last call, e.g. [2] for a double tap."""
        with self.lock:
            groups = self.pending_groups + ([1] if self.tap_pending else [])
            self.pending_groups, self.tap_pending = [], False
            return groups

    def read_ir(self):
        with self.lock:
            return {k: None if self.failed else v for k, v in self.obstacles.items()}

    def set(self, *, distance=None, edge=None, failed=None, tap=False, obstacle=None, taps=None, rear_edge=None):
        with self.lock:
            if distance is not None:
                self.distance_m = distance
            if taps:
                self.pending_groups.append(int(taps))
            if edge is not None:
                front = next((name for name in self.edges if name.startswith('front')), next(iter(self.edges)))
                self.edges[front] = edge
            if rear_edge is not None:
                rear = next((n for n in self.edges if n.startswith(('rear', 'back'))), None)
                if rear is not None:
                    self.edges[rear] = rear_edge
            if obstacle is not None:
                self.obstacles['front_left'] = obstacle
            if failed is not None:
                self.failed = failed
            if tap:
                self.tap_pending = True

    def close(self):
        pass


class VL53L0XRange:
    """Explicit opt-in for Adafruit VL53L0X only; range is reported in millimetres."""
    def __init__(self, config):
        import board
        import adafruit_vl53l0x
        self.i2c = board.I2C()
        try:
            self.device = adafruit_vl53l0x.VL53L0X(self.i2c, address=config.tof_address)
            self.device.io_timeout_s = config.sensor_timeout
            self.device.measurement_timing_budget = 33000
        except BaseException:
            self.i2c.deinit()
            raise

    def read_m(self):
        return self.device.range / 1000.0

    def close(self):
        self.i2c.deinit()


class HCSR04Range:
    """One fresh, bounded echo per read; no cached median can hide a missing echo.

    Uses GPIO Zero pin-edge timestamps, rather than busy-polling in Python.
    Linux scheduling and the selected GPIO backend still affect accuracy.
    """
    def __init__(self, config):
        from gpiozero import InputDevice, DigitalOutputDevice
        self.config = config
        self.trigger = self.echo = None
        self.lock = threading.Lock()
        self.complete = threading.Event()
        self.listening = False
        self.rise = self.width = None
        self.last_trigger = -math.inf
        try:
            self.trigger = DigitalOutputDevice(config.ultrasonic_trigger_pin, initial_value=False)
            self.echo = InputDevice(config.ultrasonic_echo_pin, pull_up=False)
            self.echo.pin.edges = 'both'
            self.echo.pin.bounce = None
            self.echo.pin.when_changed = self._edge
        except BaseException:
            self.close()
            raise

    def _edge(self, ticks, high):
        with self.lock:
            if not self.listening:
                return
            if high and self.rise is None:
                self.rise = ticks
            elif not high and self.rise is not None:
                self.width = self.echo.pin_factory.ticks_diff(ticks, self.rise)
                self.listening = False
                self.complete.set()

    def read_m(self):
        delay = self.config.ultrasonic_min_interval - (time.monotonic() - self.last_trigger)
        if delay > 0:
            time.sleep(delay)
        with self.lock:
            self.listening = False
            self.rise = self.width = None
            self.complete.clear()
            if self.echo.is_active:
                return None  # stuck high, or an unfinished previous echo
            self.listening = True
        self.last_trigger = time.monotonic()
        try:
            try:
                self.trigger.on()
                time.sleep(0.00001)
            finally:
                self.trigger.off()
            received = self.complete.wait(self.config.ultrasonic_timeout)
        finally:
            with self.lock:
                self.listening = False
        with self.lock:
            width = self.width
        if not received or width is None or not 0 < width <= self.config.ultrasonic_timeout:
            return None
        distance = width * 343.0 / 2
        if not math.isfinite(distance) or not self.config.min_range_m <= distance <= self.config.max_range_m:
            return None
        return distance

    def close(self):
        with self.lock:
            self.listening = False
        self.complete.set()
        try:
            if self.trigger is not None:
                try:
                    self.trigger.off()
                finally:
                    self.trigger.close()
        finally:
            if self.echo is not None:
                self.echo.pin.when_changed = None
                self.echo.close()


class HardwareSensors:
    def __init__(self, config):
        config.validate(sensors_only=True)
        from gpiozero import DigitalInputDevice
        self.cliffs, self.ir, self.tap_input, self.range = {}, {}, None, None
        self.mpu = None
        self.on_edge = None  # set by the controller: called from the GPIO thread the instant an edge appears
        self.tap_lock = threading.Lock()
        self.tap_pending = False
        self.last_tap = -math.inf
        try:
            for name, pin in config.cliff_pins.items():
                device = DigitalInputDevice(pin, pull_up=config.cliff_pull_up)
                # Edge = logical value equal to cliff_active_state; fire on that transition.
                if config.cliff_active_state:
                    device.when_activated = self._edge
                else:
                    device.when_deactivated = self._edge
                self.cliffs[name] = device
            self.cliff_active = config.cliff_active_state
            for name, pin in config.ir_pins.items():
                self.ir[name] = DigitalInputDevice(pin, pull_up=config.ir_pull_up)
            self.ir_active = config.ir_active_state
            if config.tap_backend == 'mpu6050':
                from .hardware import MPUTapSource
                self.mpu = MPUTapSource(config)
            elif config.tap_pin is not None:
                self.tap_input = DigitalInputDevice(config.tap_pin, pull_up=config.tap_pull_up, bounce_time=0.08)
                if config.tap_active_state:
                    self.tap_input.when_activated = self._on_tap
                else:
                    self.tap_input.when_deactivated = self._on_tap
            if config.tof_backend == 'vl53l0x':
                self.range = VL53L0XRange(config)
            elif config.tof_backend == 'hcsr04':
                self.range = HCSR04Range(config)
            elif config.tof_backend == 'hcsr04_gpiozero':
                from .hardware import GpiozeroRange
                self.range = GpiozeroRange(config)
            else:
                module, name = config.tof_factory.split(':')
                self.range = getattr(importlib.import_module(module), name)(config)
        except BaseException:
            self.close()
            raise

    def _on_tap(self):
        with self.tap_lock:
            now = time.monotonic()
            if now - self.last_tap >= 0.15:
                self.tap_pending, self.last_tap = True, now

    def _edge(self):
        callback = self.on_edge
        if callback is not None:
            try:
                callback()
            except Exception:
                log.exception('Edge callback failed')

    def tap(self):
        with self.tap_lock:
            result, self.tap_pending = self.tap_pending, False
            return result

    def tap_groups(self):
        if self.mpu is not None:
            return self.mpu.pop_groups()
        return [1] if self.tap() else []

    def set_tap_mute(self, check):
        if self.mpu is not None:
            self.mpu.mute_check = check

    def read_cliffs(self):
        return {name: bool(device.is_active == self.cliff_active) for name, device in self.cliffs.items()}

    def read_range(self):
        return self.range.read_m()

    def read_ir(self):
        return {name: bool(device.is_active == self.ir_active) for name, device in self.ir.items()}

    def close(self):
        for device in list(self.cliffs.values()) + list(self.ir.values()) + [self.tap_input, self.range, self.mpu]:
            if device is not None:
                device.close()


class RangeWorker:
    """Slow/blocking I2C reads never block the safety loop. Stale samples trip safety."""
    def __init__(self, source, config):
        self.source, self.config = source, config
        self.lock = threading.Lock()
        self.latest = SensorReading()
        self.stop_event = threading.Event()
        self.thread = threading.Thread(target=self._run, name='range', daemon=True)

    def start(self):
        self.thread.start()

    def snapshot(self):
        with self.lock:
            return self.latest

    def _run(self):
        while not self.stop_event.is_set():
            started = time.monotonic()
            try:
                distance = self.source.read_range()
                valid = distance is not None and math.isfinite(distance) and self.config.min_range_m <= distance <= self.config.max_range_m
            except Exception:
                log.exception('Range read failed')
                distance, valid = None, False
            # Timestamp the START: a delayed driver cannot make old data fresh.
            with self.lock:
                self.latest = SensorReading(distance, started, valid)
            log.debug('Range: %s', self.latest)
            self.stop_event.wait(max(0, 1 / self.config.sensor_hz - (time.monotonic() - started)))

    def close(self):
        self.stop_event.set()
        if self.thread.is_alive():
            self.thread.join(timeout=1)
        return not self.thread.is_alive()
