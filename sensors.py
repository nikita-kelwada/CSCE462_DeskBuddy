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
    def __init__(self):
        self.lock = threading.Lock()
        self.distance_m = 0.9
        self.edges = {'front_left': False, 'front_right': False, 'rear_left': False, 'rear_right': False}
        self.failed = False
        self.tap_pending = False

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

    def set(self, *, distance=None, edge=None, failed=None, tap=False):
        with self.lock:
            if distance is not None:
                self.distance_m = distance
            if edge is not None:
                self.edges['front_left'] = edge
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


class HardwareSensors:
    def __init__(self, config):
        from gpiozero import DigitalInputDevice
        self.cliffs, self.tap_input, self.range = {}, None, None
        self.tap_lock = threading.Lock()
        self.tap_pending = False
        self.last_tap = -math.inf
        try:
            for name, pin in config.cliff_pins.items():
                self.cliffs[name] = DigitalInputDevice(pin, pull_up=config.cliff_pull_up)
            self.cliff_active = config.cliff_active_state
            if config.tap_pin is not None:
                self.tap_input = DigitalInputDevice(config.tap_pin, pull_up=config.tap_pull_up, bounce_time=0.08)
                if config.tap_active_state:
                    self.tap_input.when_activated = self._on_tap
                else:
                    self.tap_input.when_deactivated = self._on_tap
            if config.tof_backend == 'vl53l0x':
                self.range = VL53L0XRange(config)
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

    def tap(self):
        with self.tap_lock:
            result, self.tap_pending = self.tap_pending, False
            return result

    def read_cliffs(self):
        return {name: bool(device.is_active == self.cliff_active) for name, device in self.cliffs.items()}

    def read_range(self):
        return self.range.read_m()

    def close(self):
        for device in list(self.cliffs.values()) + [self.tap_input, self.range]:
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
