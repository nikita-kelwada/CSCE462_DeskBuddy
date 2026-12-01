"""Fail-closed safety monitor with immediate cliff interlocks and latched cliff faults."""
import logging
import math
import threading
import time

log = logging.getLogger(__name__)


LIFTED = 'Edges front and back: robot lifted? Put it back on the desk'

class SafetyMonitor:
    def __init__(self, motors, source, ranges, camera, config):
        self.motors, self.source, self.ranges = motors, source, ranges
        self.camera, self.config = camera, config
        self.lock = threading.RLock()
        self.edge_lock = threading.Lock()
        self.reason = 'Startup: inspect surface and reset'
        self.healthy_since = None
        self.last_check = None
        self.previous_edges = None
        self.previous_ir = None
        self.front_edge = self.back_edge = False
        # Latched faults (cliff fault, operator stop, controller crash) need an explicit reset;
        # with config.auto_rearm every other fault clears itself once readings are healthy.
        self.latched = False
        self.stop_event = threading.Event()
        self.thread = threading.Thread(target=self._run, name='safety', daemon=True)

    @staticmethod
    def _latch_edge(fault):
        # Picked up / set down is normal handling: it re-arms by itself once the robot has been back
        # on the table for safe_settle (2026-12-01: a latched lift froze the robot until a manual
        # reset). Invalid cliff wiring and latch-mode desk edges still need an explicit reset.
        return fault != LIFTED

    def trip(self, reason, *, latch=False):
        with self.lock:
            if self.reason != reason:
                log.warning('Safety stop: %s', reason)
            self.reason = reason
            self.latched = self.latched or latch
            self.healthy_since = None
            self.motors.emergency_stop()

    def _edges(self, edges):
        front = any(v for k, v in edges.items() if not k.startswith(('rear', 'back')))
        back = any(v for k, v in edges.items() if not k.startswith('front'))
        return front, back

    def _check_edges(self):
        # GPIO callbacks must brake without waiting for camera/range locks.
        with self.edge_lock:
            edges = self.source.read_cliffs()
            valid = bool(edges) and (not self.config.cliff_pins or set(edges) == set(self.config.cliff_pins))
            valid = valid and all(type(v) is bool for v in edges.values())
            front, back = self._edges(edges) if valid else (True, True)
            self.front_edge, self.back_edge = front, back
            if self.config.cliff_mode == 'directional':
                self.motors.set_edges(front, back)
            if not valid:
                fault = 'Cliff sensor invalid'
            elif front and back and self.config.cliff_mode == 'directional':
                fault = LIFTED
            elif self.config.cliff_mode != 'directional' and any(edges.values()):
                fault = 'Desk edge detected; reposition manually'
            else:
                fault = None
            if fault:
                self.motors.emergency_stop()
            self.previous_edges = edges.copy()
            return fault

    def on_edge(self):
        try:
            fault = self._check_edges()
        except Exception:
            self.motors.emergency_stop()
            log.exception('Cliff callback failed')
            fault = 'Cliff sensor exception'
        if fault:
            self.trip(fault, latch=self._latch_edge(fault))

    def check(self, now=None):
        with self.lock:
            try:
                edge_fault = self._check_edges()
                if edge_fault:
                    self.trip(edge_fault, latch=self._latch_edge(edge_fault))
                    return False
                obstacles = self.source.read_ir()
                self.previous_ir = obstacles.copy()
                reading = self.ranges.snapshot()
                person = self.camera.snapshot()
                if now is None:
                    now = time.monotonic()
                if (set(obstacles) != set(self.config.ir_pins) and bool(self.config.ir_pins)
                      or any(type(value) is not bool for value in obstacles.values())):
                    fault = 'IR obstacle sensor invalid'
                elif any(obstacles.values()):
                    fault = 'IR obstacle detected; inspect and reset'
                elif (not reading.valid or reading.distance_m is None
                      or not math.isfinite(reading.distance_m)
                      or not self.config.min_range_m <= reading.distance_m <= self.config.max_range_m
                      or not 0 <= now - reading.timestamp <= self.config.sensor_timeout):
                    fault = 'Range sensor invalid or stale'
                elif not person.valid or not 0 <= now - person.timestamp <= self.config.camera_timeout:
                    fault = 'Camera invalid or stale'
                elif not self.motors.watchdog(now):
                    fault = 'Control command timeout'
                elif self.last_check is not None and now - self.last_check > self.config.command_timeout:
                    fault = 'Safety monitor missed deadline'
                else:
                    fault = None
                self.last_check = now
                if fault:
                    self.trip(fault)
                    return False
                if self.healthy_since is None:
                    self.healthy_since = now
                if (self.reason and self.config.auto_rearm and not self.latched
                        and now - self.healthy_since >= self.config.safe_settle):
                    log.info('Safety auto re-arm after: %s', self.reason)
                    self.reason = ''
                    self.motors.arm(now)
                return True
            except Exception:
                log.exception('Safety sensor failure')
                self.trip('Safety sensor exception')
                return False

    def reset(self, now=None):
        with self.lock:
            healthy = self.check(now)
            if now is None:
                now = time.monotonic()
            if (not healthy or self.healthy_since is None
                    or now - self.healthy_since < self.config.safe_settle):
                return False
            self.reason = ''
            self.latched = False
            self.motors.arm(now)
            log.info('Safety reset; motor commands enabled')
            return True

    def start(self):
        self.thread.start()

    def _run(self):
        try:
            while not self.stop_event.is_set():
                self.check()
                self.stop_event.wait(1 / self.config.safety_hz)
        except BaseException:
            log.exception('Safety monitor terminated')
        finally:
            self.motors.emergency_stop()

    def close(self):
        self.stop_event.set()
        if self.thread.is_alive():
            self.thread.join(timeout=1)
        self.motors.emergency_stop()
