#!/usr/bin/env python3
"""Desk-edge test on the real robot, through the SAME code the app uses.

The cliff sensor interrupt -> SafetyMonitor.on_edge -> MotorController.set_edges, whose edge
reflex reverses at once (edge_reflex_seconds / edge_reflex_power in the config). After that it
copies the follower: front edge -> keep reversing until the back sensors see an edge or EDGE_BACKOFF s;
back edge -> keep moving forward for BACK_EDGE_FORWARD s. Then stop. A 100 Hz safety
poll runs too, exactly like the app. No camera, no screen, no sound.

Each run you place the robot facing the edge and press Enter; it drives at follow_speed until
the edge, and reports:
  - how long from the sensor firing to the wheels reversing (should be a few ms)
  - how long the front sensor stayed over the edge (long = it got far over the lip)
  - whether it went FRONT + BACK (= tipped / lifted)
  - interrupt or 100 Hz poll caught it
Log: data/edge_test.log

Stop the app first (it owns the GPIO pins):
  pkill -f "scripts/start_deskbuddy[.]sh"; pkill -f "python3 web_app[.]py"
Run:
  python3 scripts/edge_test.py            front edge (drives forward)
  python3 scripts/edge_test.py --back     back edge (drives backward toward a rear edge)
  python3 scripts/edge_test.py --speed 0.6   try another drive power
Keep a hand near the robot. Ctrl-C stops the wheels at once.
"""
import argparse
import logging
from pathlib import Path
import sys
import threading
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from deskbuddy.config import load_config
from deskbuddy.follow import BACK_EDGE_FORWARD, EDGE_BACKOFF
from deskbuddy.motors import STOP, Motion, MotorController
from deskbuddy.safety import SafetyMonitor

MAX_DRIVE = 6.0      # s without finding an edge -> stop (it was placed too far away)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--config', default=str(ROOT / 'config.deskbuddy.json'))
    parser.add_argument('--back', action='store_true', help='test the back edge (drive backward)')
    parser.add_argument('--speed', type=float, help='drive power (default: follow_speed from the config)')
    parser.add_argument('--log', default=str(ROOT / 'data' / 'edge_test.log'))
    args = parser.parse_args()

    config = load_config(args.config)
    config.tap_backend, config.tap_pin = 'gpio', None    # no tap sensor needed: skip the MPU6050
    speed = args.speed if args.speed is not None else config.follow_speed
    if not 0.2 <= speed <= 1.0:
        parser.error('--speed must be from 0.2 to 1.0')
    log = logging.getLogger('edge_test')
    log.setLevel(logging.INFO)
    for handler in (logging.FileHandler(args.log), logging.StreamHandler(sys.stdout)):
        handler.setFormatter(logging.Formatter('%(asctime)s.%(msecs)03d %(message)s', '%H:%M:%S'))
        log.addHandler(handler)

    from deskbuddy.sensors import HardwareSensors
    if config.motor_backend == 'l298n_pwm_inputs':
        from deskbuddy.hardware import TrimmedL298NDriver
        driver = TrimmedL298NDriver(config)
    else:
        from deskbuddy.motors import GPIOZeroDriver
        driver = GPIOZeroDriver(config)
    motors = MotorController(driver, config)
    sensors = HardwareSensors(config)

    # ---- record every motor write and every edge change, with timestamps
    events = []
    lock = threading.Lock()
    real_write = driver.write

    def write(motion):
        real_write(motion)
        with lock:
            events.append((time.monotonic(), 'motor', motion))
    driver.write = write
    real_set_edges = motors.set_edges

    def set_edges(front, back):
        with lock:
            events.append((time.monotonic(), 'edges', (bool(front), bool(back), threading.current_thread().name)))
        real_set_edges(front, back)
    motors.set_edges = set_edges

    class NoCamera:                     # safety.on_edge only needs the cliff sensors and the motors
        def snapshot(self):
            return None
    safety = SafetyMonitor(motors, sensors, None, NoCamera(), config)
    sensors.on_edge = safety.on_edge     # the interrupt path, as in the app
    stop_poll = threading.Event()

    def poll():                          # the app's 100 Hz safety poll (cliff part)
        while not stop_poll.is_set():
            safety.on_edge()
            stop_poll.wait(1 / config.safety_hz)
    threading.Thread(target=poll, name='safety-poll', daemon=True).start()

    backoff_s = config.edge_backoff_seconds or EDGE_BACKOFF        # same settings the app uses
    forward_s = config.edge_forward_seconds or BACK_EDGE_FORWARD
    direction = -1 if args.back else 1
    side = 'back' if args.back else 'front'
    log.info('edge test: %s edge, drive power %.2f, reflex %.2f s at %.2f, then %s %.2f s at %.2f, hold %.1f s',
             side, speed, config.edge_reflex_seconds, config.edge_reflex_power,
             'forward' if args.back else 'reverse (until back edge) up to',
             forward_s if args.back else backoff_s,
             config.edge_backoff_power, config.edge_hold_seconds)
    if config.edge_reflex_seconds <= 0:
        log.info('WARNING: edge_reflex_seconds is 0 in the config: the reflex is OFF, it will only brake')
    run = 0
    try:
        while True:
            cliffs = sensors.read_cliffs()
            state = ' '.join(f'{k}={"EDGE" if v else "table"}' for k, v in cliffs.items())
            print(f'\nsensors now: {state}')
            answer = input(f'Place it {"backing" if args.back else "facing"} the edge, 15-40 cm away. '
                           f'Enter = go, q = quit: ').strip().lower()
            if answer == 'q':
                break
            cliffs = sensors.read_cliffs()
            if any(cliffs.values()):
                print('A sensor already sees an edge: move it back onto the table first.')
                continue
            run += 1
            with lock:
                events.clear()
            safety.reason = None
            motors.set_edges(False, False)
            motors.front_hold_until = motors.back_hold_until = float('-inf')
            motors.arm(time.monotonic())
            drive = Motion(direction * speed, direction * speed)
            started = time.monotonic()
            hit_at = None
            back_power = config.edge_backoff_power
            # control loop like the app's (30 Hz)
            while True:
                now = time.monotonic()
                edge = motors.back_edge if args.back else motors.front_edge
                if hit_at is None and edge:
                    hit_at = now
                if hit_at is None:
                    if now - started > MAX_DRIVE:
                        log.info('run %d: no edge within %.0f s (start closer)', run, MAX_DRIVE)
                        break
                    motors.command(drive, now)
                elif now - hit_at < (forward_s if args.back else backoff_s):
                    if not args.back and motors.back_edge:    # reversed back to the other edge: stop
                        log.info('run %d: reached a back edge %.2f s into the back-off', run, now - hit_at)
                        break
                    motors.command(Motion(-direction * back_power, -direction * back_power), now)
                else:
                    break
                time.sleep(1 / config.control_hz)
            motors.command(STOP, time.monotonic())
            motors.stop(time.monotonic())
            time.sleep(0.3)
            report(log, run, events, lock, direction, side)
    except KeyboardInterrupt:
        print()
    finally:
        motors.emergency_stop()
        stop_poll.set()
        try:
            sensors.close()
        finally:
            driver.close()
        log.info('stopped')


def report(log, run, events, lock, direction, side):
    with lock:
        ev = list(events)
    first = next(((t, data) for t, kind, data in ev
                  if kind == 'edges' and (data[1] if direction < 0 else data[0])), None)
    if first is None:
        log.info('run %d: the %s sensors never saw the edge', run, side)
        return
    t_edge, (_, _, thread) = first
    caught_by = 'safety poll' if thread == 'safety-poll' else 'interrupt'
    away = next((t for t, kind, m in ev if kind == 'motor' and t >= t_edge
                 and m.left * direction < 0 and m.right * direction < 0), None)
    stopped = next((t for t, kind, m in ev if kind == 'motor' and t >= t_edge and m == STOP), None)
    # how long that side's sensor stayed over the edge
    over_until = t_edge
    for t, kind, data in ev:
        if kind == 'edges' and t >= t_edge:
            if (data[1] if direction < 0 else data[0]):
                over_until = t
            else:
                break
    lifted = any(kind == 'edges' and data[0] and data[1] for t, kind, data in ev)
    last_drive = max((t for t, kind, m in ev if kind == 'motor' and t <= t_edge
                      and m.left * direction > 0), default=None)
    verdict = 'TIPPED / LIFTED (front and back both saw an edge)' if lifted else 'OK'
    if away is None:
        verdict = 'NO REVERSE: only braked'
    log.info('run %d: %s edge caught by the %s | reverse after %s | brake-only gap %s | sensor over the edge %.0f ms | %s',
             run, side, caught_by,
             f'{(away - t_edge) * 1000:.1f} ms' if away is not None else 'never',
             f'{(away - stopped) * 1000:.0f} ms' if away is not None and stopped is not None and stopped < away else 'none',
             (over_until - t_edge) * 1000, verdict)
    if last_drive is not None:
        log.info('       last drive command %.0f ms before the edge', (t_edge - last_drive) * 1000)


if __name__ == '__main__':
    main()
