"""Only MotorController writes outputs. Its lock serializes safety and control."""
from dataclasses import dataclass
import logging
import math
import threading
import time

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class Motion:
    left: float = 0.0
    right: float = 0.0


STOP = Motion()


class MockMotorDriver:
    def __init__(self):
        self.output = STOP

    def write(self, motion):
        if motion != self.output:
            log.debug('Motor output L=%.3f R=%.3f', motion.left, motion.right)
        self.output = motion

    def close(self):
        self.write(STOP)


class GPIOZeroDriver:
    """Two-input PWM bridge, optionally with one shared L298N ENA/ENB gate."""
    def __init__(self, config):
        from gpiozero import Motor
        self.left = self.right = None
        self.enable = None
        self.signs = (-1 if config.invert_left else 1, -1 if config.invert_right else 1)
        try:
            if config.motor_backend == 'l298n_shared_enable':
                from gpiozero import DigitalOutputDevice
                self.enable = DigitalOutputDevice(config.motor_enable_pin, initial_value=False)
            self.left = Motor(*config.left_pins, pwm=True)
            self.right = Motor(*config.right_pins, pwm=True)
            self.write(STOP)
        except BaseException:
            self.close()
            raise

    def write(self, motion):
        error = None
        if self.enable is not None:
            try:
                # Disable both bridges while updating direction/PWM inputs.
                self.enable.off()
            except Exception as exc:
                error = exc
        for motor, value, sign in zip((self.left, self.right), (motion.left, motion.right), self.signs):
            if motor is not None:
                try:
                    if self.enable is not None and error is not None:
                        value = 0
                    value *= sign
                    if value == 0:
                        motor.stop()
                    elif value > 0:
                        motor.forward(value)
                    else:
                        motor.backward(-value)
                except Exception as exc:
                    error = exc
        if error is not None:
            raise error
        if self.enable is not None and motion != STOP:
            self.enable.on()

    def close(self):
        error = None
        if self.enable is not None:
            try:
                self.enable.off()
            except Exception as exc:
                error = exc
        for motor in (self.left, self.right):
            if motor is not None:
                try:
                    try:
                        motor.stop()
                    finally:
                        motor.close()
                except Exception as exc:
                    error = exc
        if self.enable is not None:
            try:
                self.enable.close()
            except Exception as exc:
                error = exc
        if error is not None:
            raise error


class MotorController:
    def __init__(self, driver, config, now=None):
        self.driver, self.config = driver, config
        self.lock = threading.RLock()
        self.inhibited = True
        self.output = STOP
        self.last_command = time.monotonic() if now is None else now
        self.last_update = self.last_command
        # Directional cliff interlock (cliff_mode='directional'), as in diagnostics.py:
        # a front edge forbids any wheel turning forward, a back edge any wheel turning backward.
        self.front_edge = self.back_edge = False
        self.driver.write(STOP)

    def blocked(self, motion):
        return ((self.front_edge and (motion.left > 0 or motion.right > 0)) or
                (self.back_edge and (motion.left < 0 or motion.right < 0)))

    def set_edges(self, front, back):
        """Called by the safety worker / GPIO edge callback. Brakes at once if now unsafe."""
        with self.lock:
            self.front_edge, self.back_edge = bool(front), bool(back)
            if self.blocked(self.output):
                self.output = STOP
                self.driver.write(STOP)

    def emergency_stop(self):
        with self.lock:
            self.inhibited = True
            self.output = STOP
            self.driver.write(STOP)

    def arm(self, now):
        with self.lock:
            self.last_command = self.last_update = now
            self.inhibited = False

    def command(self, motion, now):
        with self.lock:
            values = (motion.left, motion.right)
            if any(not math.isfinite(v) or abs(v) > 1 for v in values):
                self.emergency_stop()
                raise ValueError('Invalid motor command')
            dt = min(max(0, now - self.last_update), 0.1)
            self.last_update = self.last_command = now
            if self.inhibited or motion == STOP or self.blocked(motion):
                output = STOP
            else:
                step = self.config.acceleration * dt
                def ramp(old, target):
                    # Pass through zero before changing direction.
                    if old * target < 0:
                        return 0.0
                    return old + max(-step, min(step, target - old))
                output = Motion(ramp(self.output.left, motion.left), ramp(self.output.right, motion.right))
            try:
                self.driver.write(output)
                self.output = output
            except BaseException:
                self.emergency_stop()
                raise

    def watchdog(self, now):
        with self.lock:
            if not self.inhibited and now - self.last_command > self.config.command_timeout:
                self.emergency_stop()
                return False
            return True

    def forward(self, speed, now):
        self.command(Motion(speed, speed), now)

    def backward(self, speed, now):
        self.command(Motion(-speed, -speed), now)

    def turn_left(self, speed, now):
        self.command(Motion(-speed, speed), now)

    def turn_right(self, speed, now):
        self.command(Motion(speed, -speed), now)

    def stop(self, now):
        self.command(STOP, now)

    def close(self):
        try:
            self.emergency_stop()
        finally:
            self.driver.close()


def decide_motion(person, sensors, config, now, rear_verified=False):
    """Independent pure planner; all commands still pass through the safety latch."""
    if (not person.detected or not person.valid or now - person.timestamp > config.camera_timeout
            or person.timestamp > now or not math.isfinite(person.x) or abs(person.x) > 1):
        return STOP
    distance = sensors.distance_m
    if (distance is None or not math.isfinite(distance)
            or not config.min_range_m <= distance <= config.max_range_m
            or now - sensors.timestamp > config.sensor_timeout or sensors.timestamp > now
            or not sensors.valid):
        return STOP
    # Range sensor measures whatever is in front, not necessarily the tracked person.
    if distance < config.near_m:
        return Motion(-config.reverse_speed, -config.reverse_speed) if rear_verified else STOP
    if abs(person.x) > config.center_deadband:
        s = config.turn_speed if person.x > 0 else -config.turn_speed
        return Motion(s, -s)
    if distance > config.far_m:
        return Motion(config.forward_speed, config.forward_speed)
    return STOP
