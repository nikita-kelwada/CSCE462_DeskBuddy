#!/usr/bin/env python3
"""
Desk assistant - HC-SR04 + cliff sensor tests (motors NOT needed).

Usage:
  python3 test_sensors.py hc      # live distance readout
  python3 test_sensors.py cliff   # live raw cliff sensor values
  python3 test_sensors.py sim     # simulated drive logic, prints what the tires WOULD do
  python3 test_sensors.py watch   # scrolling log: object detected + distance, front/back cliff events

Needs: sudo apt install python3-gpiozero
(BCM numbering, not physical pin numbers)
"""
import sys
import time

from gpiozero import DigitalInputDevice, DistanceSensor

# ---------------- PINS (BCM) ----------------
HC_TRIG = 16
HC_ECHO = 20
CLIFF_FRONT = 6    # both front cliff sensors share this line
CLIFF_BACK = 21    # both back cliff sensors share this line

# Which raw value means "EDGE / no table below"? Run `cliff` mode and
# hold the robot over the table, then over the air, to find out.
# Most IR modules read 1 (HIGH) when nothing is reflecting back = edge.
EDGE_VALUE = 1

OBSTACLE_CM = 15   # sim mode: anything closer than this counts as an obstacle
# --------------------------------------------


def make_cliff(pin):
    # pull_up=None: the sensor module drives the line itself
    return DigitalInputDevice(pin, pull_up=None, active_state=True)


def test_hc():
    print("HC-SR04: move your hand in front of it. Ctrl+C to stop.")
    sensor = DistanceSensor(echo=HC_ECHO, trigger=HC_TRIG, max_distance=2.0)
    try:
        while True:
            print(f"distance: {sensor.distance * 100:6.1f} cm   ", end="\r", flush=True)
            time.sleep(0.2)
    except KeyboardInterrupt:
        print()


def test_cliff():
    print("Cliff sensors (raw). Hold over the table, then lift/over the edge.")
    print("Note which value shows up over open air, set EDGE_VALUE to that. Ctrl+C to stop.")
    front, back = make_cliff(CLIFF_FRONT), make_cliff(CLIFF_BACK)
    try:
        while True:
            print(f"front raw={int(front.value)}   back raw={int(back.value)}   ", end="\r", flush=True)
            time.sleep(0.1)
    except KeyboardInterrupt:
        print()


def edge(dev):
    return int(dev.value) == EDGE_VALUE


def test_sim():
    print("Simulated drive logic. Tires are not connected, so this only prints. Ctrl+C to stop.")
    print("  start: FORWARD | front edge -> REVERSE | back edge while reversing -> FORWARD")
    front, back = make_cliff(CLIFF_FRONT), make_cliff(CLIFF_BACK)
    hc = DistanceSensor(echo=HC_ECHO, trigger=HC_TRIG, max_distance=2.0)
    state = "FORWARD"
    print(f"-> {state}")
    try:
        while True:
            cm = hc.distance * 100
            new = state
            if state == "FORWARD" and edge(front):
                new = "REVERSE"
            elif state == "REVERSE" and edge(back):
                new = "FORWARD"
            if new != state:
                reason = "front edge" if new == "REVERSE" else "back edge"
                print(f"\n[{reason}] -> {new}")
                state = new
                time.sleep(0.3)  # crude debounce
            note = "  OBSTACLE" if cm < OBSTACLE_CM and state == "FORWARD" else ""
            print(f"{state:8s} front_edge={edge(front)!s:5} back_edge={edge(back)!s:5} dist={cm:6.1f} cm{note}   ",
                  end="\r", flush=True)
            time.sleep(0.05)
    except KeyboardInterrupt:
        print()


DETECT_CM = 50     # watch mode: closer than this = something detected


def test_watch():
    """Prints a NEW line for every event, so nothing scrolls away."""
    print(f"Watching. Prints on changes; distance every 0.5s while something is within {DETECT_CM} cm. Ctrl+C to stop.")
    front, back = make_cliff(CLIFF_FRONT), make_cliff(CLIFF_BACK)
    hc = DistanceSensor(echo=HC_ECHO, trigger=HC_TRIG, max_distance=2.0)
    near = f_edge = b_edge = False
    last_print = 0.0
    t0 = time.time()

    def log(msg):
        print(f"[{time.time() - t0:7.2f}s] {msg}")

    try:
        while True:
            cm = hc.distance * 100
            now_near = cm < DETECT_CM
            if now_near != near:
                log(f"OBJECT DETECTED at {cm:.1f} cm" if now_near else "object gone")
                near = now_near
            elif near and time.time() - last_print > 0.5:
                log(f"  distance: {cm:.1f} cm")
                last_print = time.time()

            fe, be = edge(front), edge(back)
            if fe != f_edge:
                log("FRONT CLIFF DETECTED" if fe else "front cliff clear")
                f_edge = fe
            if be != b_edge:
                log("BACK CLIFF DETECTED" if be else "back cliff clear")
                b_edge = be
            time.sleep(0.05)
    except KeyboardInterrupt:
        print()


MODES = {"hc": test_hc, "cliff": test_cliff, "sim": test_sim, "watch": test_watch}

if __name__ == "__main__":
    mode = sys.argv[1] if len(sys.argv) > 1 else ""
    if mode in MODES:
        MODES[mode]()
    else:
        print(__doc__)
