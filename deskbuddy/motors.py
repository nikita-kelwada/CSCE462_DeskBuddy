"""Only MotorController writes outputs. Its lock serializes safety and control."""
from dataclasses import dataclass
import logging
import math
import threading
import time

log = logging.getLogger(__name__)

WHEEL_SPEED_LEVELS = (0.52, 0.54, 0.56, 0.58, 0.60)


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
        self.speed_limit = WHEEL_SPEED_LEVELS[0]
        # After a cliff sensor clears, keep blocking that direction for edge_hold_seconds: at the
        # lip a sensor can flicker edge/table and let the robot creep forward again (2026-12-01).
        self.front_hold_until = self.back_hold_until = -math.inf
        # Edge reflex (edge_reflex_seconds): the cliff interrupt itself reverses off the edge instead
        # of only braking and waiting ~0.1 s for the follower's next update (it nearly fell, 2026-12-01).
        self.reflex_motion, self.reflex_until = STOP, -math.inf
        # ...then the move-off (edge_backoff_* / edge_forward_seconds), exactly like scripts/edge_test.py:
        # front edge -> keep reversing until a back edge or the time limit; back edge -> forward briefly.
        # It lives here so EVERY movement gets it: follow, come, retreat, wiggle, phone check-in, manual.
        self.escape_motion, self.escape_until = STOP, -math.inf
        self.driver.write(STOP)

    def blocked(self, motion):
        now = time.monotonic()                   # the edge hold always runs on the real clock
        front = self.front_edge or now < self.front_hold_until
        back = self.back_edge or now < self.back_hold_until
        return ((front and (motion.left > 0 or motion.right > 0)) or
                (back and (motion.left < 0 or motion.right < 0)))

    def set_speed_limit(self, value):
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or not any(math.isclose(value, level, abs_tol=1e-6) for level in WHEEL_SPEED_LEVELS):
            raise ValueError('Choose one of the five wheel speed levels.')
        with self.lock:
            self.speed_limit = float(value)

    def set_edges(self, front, back):
        """Called by the safety worker / GPIO edge callback. Brakes at once if now unsafe."""
        with self.lock:
            now = time.monotonic()
            hold = self.config.edge_hold_seconds
            if hold > 0 and self.front_edge and not front:
                self.front_hold_until = now + hold
            if hold > 0 and self.back_edge and not back:
                self.back_hold_until = now + hold
            new_front = front and not back and not self.front_edge
            new_back = back and not front and not self.back_edge
            out = self.output
            self.front_edge, self.back_edge = bool(front), bool(back)
            reflex, power = self.config.edge_reflex_seconds, self.config.edge_reflex_power
            if reflex > 0 and not self.inhibited:
                if now < max(self.reflex_until, self.escape_until):
                    pass                                                   # one at a time: never bounce
                elif new_front and (out.left > 0 or out.right > 0):          # was driving into it
                    self._start_reflex(-1, now + reflex, now + self.config.edge_backoff_seconds)
                elif new_back and (out.left < 0 or out.right < 0):         # was backing into it
                    self._start_reflex(1, now + reflex, now + self.config.edge_forward_seconds)
                motion = self._reflex_now(now)
                if motion is not None and not self.blocked(motion):
                    self._write(motion)
                    return
            if self.blocked(self.output):
                # e.g. reversing off a front edge reached a back edge: squeezed between two, just stop
                self.reflex_until = self.escape_until = -math.inf
                self.output = STOP
                self.driver.write(STOP)

    def _start_reflex(self, direction, reflex_until, escape_until):
        power, away = self.config.edge_reflex_power, self.config.edge_backoff_power
        self.reflex_motion, self.reflex_until = Motion(direction * power, direction * power), reflex_until
        self.escape_motion, self.escape_until = Motion(direction * away, direction * away), escape_until

    def _reflex_now(self, now):
        """The edge reflex / move-off motion that is running now, or None."""
        if now < self.reflex_until:
            return self.reflex_motion
        if now < self.escape_until:
            return self.escape_motion
        return None

    def _write(self, output):
        try:
            self.driver.write(output)
            self.output = output
        except BaseException:
            self.emergency_stop()
            raise

    def emergency_stop(self):
        with self.lock:
            self.inhibited = True
            self.reflex_until = self.escape_until = -math.inf
            self.output = STOP
            self.driver.write(STOP)

    def arm(self, now):
        with self.lock:
            self.last_command = self.last_update = now
            self.inhibited = False

    def command(self, motion, now):
        with self.lock:
            values = (motion.left, motion.right)
            if any(not math.isfinite(v) or abs(v) > 1 for v in values):   # check BEFORE clamping:
                self.emergency_stop()                                      # a NaN must stop, not clamp
                raise ValueError('Invalid motor command')
            # One dashboard limit applies equally to manual and autonomous wheel commands.
            motion = Motion(max(-self.speed_limit, min(self.speed_limit, motion.left)),
                            max(-self.speed_limit, min(self.speed_limit, motion.right)))
            dt = min(max(0, now - self.last_update), 0.1)
            self.last_update = self.last_command = now
            decel = self.config.deceleration
            mono = time.monotonic()
            near_front = self.front_edge or mono < self.front_hold_until
            near_back = self.back_edge or mono < self.back_hold_until
            escaping = ((near_front and motion.left < 0 and motion.right < 0) or
                        (near_back and motion.left > 0 and motion.right > 0))
            running = None if self.inhibited else self._reflex_now(mono)
            if running is not None:
                if not self.blocked(running):
                    self._write(running)         # edge reflex / move-off still running: nothing overrides it
                    return
                self.reflex_until = self.escape_until = -math.inf   # reached the other edge: stop
            if self.inhibited or self.blocked(motion) or (motion == STOP and not decel):
                output = STOP                    # safety stops (and stops without a decel ramp) are instant
            elif escaping:
                output = motion                  # moving away from an edge: full asked power at once, no ramp
            else:
                up, down = self.config.acceleration * dt, (decel or math.inf) * dt
                def ramp(old, target):
                    if old * target < 0:
                        target = 0.0             # slow to zero before changing direction
                    if abs(target) < abs(old):   # slowing down (or stopping): deceleration rate
                        return old + max(-down, min(down, target - old))
                    return old + max(-up, min(up, target - old))
                output = Motion(ramp(self.output.left, motion.left), ramp(self.output.right, motion.right))
                if abs(output.left) < 1e-6 and abs(output.right) < 1e-6:
                    output = STOP
            self._write(output)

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
