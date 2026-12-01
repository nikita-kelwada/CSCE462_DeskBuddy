#!/usr/bin/env python3
"""
Desk assistant robot - full hardware test (display not included).

Usage:  python3 scripts/hardware/diagnostics.py <mode>
  check    quick one-shot PASS/FAIL of sensors, IMU, camera, power
  watch    scrolling log: object distance, front/back cliff, light sensor
  motors   spin each wheel forward/back, then both (WHEELS OFF THE DESK!)
  drive    forward -> front edge = BRAKE, reverse a few s, stop -> forward again
           (back edge while reversing = BRAKE immediately)
  imu      live accelerometer values
  tap      tap the robot: 2 taps = meow, 3 taps = purr (see TAP_ACTIONS)
  audio    speaker test + one meow (no mic on this build)
  camera   save a still to /tmp/camera_test.jpg
  detect   camera person detection only, NO motors (saves /tmp/detect.jpg every second)
  follow   find a person, turn to face them, drive closer; stops at FOLLOW_TARGET_CM or a desk edge
  steer    measure which way the robot turns using the camera (follow does this automatically)
  straight drive forward 2 s so you can check it goes straight (tune LEFT_TRIM / RIGHT_TRIM)
  display  play the cat animations fullscreen on the 3.5" screen (cat_gifs/ folder, or a drawn cat)
  catscreen show the robot-state cat screen (the one follow mode uses), 3 s per state
           python3 scripts/hardware/diagnostics.py display idle   -> show just one state
  sounds   play every cat sound (uses the shared deskbuddy.cat_sounds module)

Needs: sudo apt install python3-gpiozero python3-smbus2 alsa-utils i2c-tools
       detect/follow also: sudo apt install python3-opencv opencv-data python3-picamera2
       display also:       sudo apt install python3-pygame python3-pil
All pin numbers are BCM (GPIO numbers), not physical pins.
"""
import math
import os
import random
import subprocess
import sys
import threading
import time
import warnings
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

if __name__ == "__main__" and any(arg in sys.argv for arg in ("--help", "-h")):
    print(__doc__)
    raise SystemExit(0)

from gpiozero import DigitalInputDevice, DistanceSensor, OutputDevice, PWMOutputDevice

warnings.filterwarnings("ignore", message="no echo received")   # HC-SR04 sees nothing in range: fine

try:
    from deskbuddy import cat_sounds as sounds
except ImportError:
    sounds = None
    print("[note] deskbuddy/cat_sounds.py not found - running without sound")

# ---------------- PINS / SETTINGS ----------------
HC_TRIG, HC_ECHO = 16, 20          # ECHO goes through the 1k/2k divider
# Cliff sensors: a single pin, or a tuple of pins (one per TCRT5000 D0).
# Edge is reported if ANY pin in the group sees no table.
CLIFF_FRONT = (26, 23)             # front left, front right
CLIFF_BACK = (21, 12)              # back left, back right
EDGE_VALUE = 1                     # raw value that means "edge / no table"; flip if reversed
LIGHT_DO = None                    # LM393 digital-out GPIO, or None to skip it

IN1, IN2 = 5, 6                    # left motor
IN3, IN4 = 13, 19                  # right motor
EN = 25                            # ENA + ENB joined, PWM speed
SPEED = 1.0                        # 0-1
LEFT_TRIM = 1.0                    # 0-1 power scale per side. The left wheel is weak -> robot drifts left,
RIGHT_TRIM = 0.975                 #   so the right side is turned down to match. Tune with 'straight' mode.
LEFT_INVERT = False                # set True if the left wheel spins the wrong way
RIGHT_INVERT = False

# drive mode timing
BRAKE_TIME = 0.15                  # s to hold the brake before changing direction
REVERSE_TIME = 2.0                 # s to back up after a front edge
PAUSE_TIME = 1.0                   # s to sit still before driving forward again
DRIVE_SECONDS = 30                 # drive mode stops itself after this

OBSTACLE_CM = 10                   # drive mode: stop if closer than this
DETECT_CM = 50                     # watch mode: "object detected" threshold
MPU_ADDR = 0x68

# tap mode
TAP_ACTIONS = {2: "meow", 3: "purr"}   # number of taps -> sound name
TAP_THRESHOLD = 0.35               # g of sudden change that counts as a tap (lower = more sensitive)
TAP_DEBOUNCE = 0.12                # s to ignore after a tap (the board keeps ringing)
TAP_WINDOW = 0.5                   # s: taps closer than this are one group
TAP_MAX_LEN = 0.12                 # s: a real tap is a short spike; anything longer is rocking/tilt, not a tap
TAP_NOISE_MULT = 3.0               # threshold = at least this x the background shaking measured at startup
TAP_CALIBRATE = 1.0                # s of keeping still to measure background shaking before listening
TAP_MAX_THRESHOLD = 0.8            # never require more than this (so normal taps still count)

# camera / follow mode
CAM_W, CAM_H = 640, 360            # 16:9 like the IMX708 sensor (full view). Bigger = finds people further away
CAM_ROTATE_180 = True              # True if the camera is mounted upside down (it is: checked 2026-11-29)
CAM_MIRROR = False                 # flips the image left/right (only affects steering + saved images)
TURN_INVERT = False                # only used if the automatic steering check can't decide (measured by steer 2026-11-29)
FOLLOW_TARGET_CM = 15              # stop when the HC-SR04 reads closer than this (the edge sensors stop it first at a desk edge)
FACE_CLOSE_FRAC = 0.45             # ...or when a FACE fills this much of the frame width (~25-30 cm)
PERSON_CLOSE_FRAC = 0.9            # ...or when a whole-body PERSON box fills this much of the frame width
CENTER_DEADBAND = 0.35             # detect mode only: LEFT / CENTER / RIGHT labels
FOLLOW_SPEED = 0.55                # motor power during follow moves (0-1); AA pack on the driver since 2026-12-01
KICK_TIME = 0.0                    # s of full power at the start of each move (0: the AA pack needs no kick and it jerked)
                                   #   (0.12 was too short on the weak 5 V motor supply)
TURN_PULSE = 0.30                  # s per steering nudge when the person is at the image edge
TURN_PULSE_MIN = 0.15              # s per nudge when they're just off-center (scaled in between)
# Adaptive turn length (same as the project's follow.py): on the weak 5 V supply most turns didn't
# rotate the robot and fixed long ones overshot. The next fresh sighting after a turn shows what it
# did: no movement -> next turns longer, swung past the centre -> shorter.
TURN_BOOST_MIN, TURN_BOOST_MAX = 0.6, 1.5
TURN_BOOST_UP, TURN_BOOST_DOWN = 1.4, 0.7
TURN_NO_MOVE = 0.06                # |change in x| below this after a turn = the robot didn't rotate
TURN_CENTRED = 0.15                # past the centre by more than this after a turn = overshoot
STALE_DRIVE = 0.6                  # s driving without a NEW detection (tracker only holding the box) -> stop and look
SEARCH_PULSE = 0.20                # s per search step (was 0.35 when the motors ran off the Pi 5 V pin)
SEARCH_SETTLE = 0.6                # s to wait after a search step (autofocus/exposure catch up) before looking
SEARCH_LOOKS = 6                   # frames checked after each search step before turning again
PEEK_PULSE = 0.25                  # s per start-up peek turn: nobody ahead -> look left, then right, then search
PEEK_LOOKS = SEARCH_LOOKS          # frames checked at each side of the peek
MAYBE_LOOKS = 8                    # a single possible sighting -> stay still this many more frames to confirm
SONAR_PERSON_CM = 150              # distance sensor sees something within this straight ahead = maybe a person
SONAR_AHEAD_X = 0.4                # camera sighting this close to center = in front of the distance sensor
LOST_NEAR_CM = 60                  # lost them after driving: something this close ahead = they're right there
EDGE_STUCK_COUNT = 6               # this many front-edge hits within 5 s = stuck -> stop
FACE_DEADBAND = 0.25               # while staying: only turn to re-face the person if they're further off than this
EDGE_FIND_TIMEOUT = 20             # s to search for the person after an edge, then just wait in place
FOUND_SOUND_GAP = 10               # s: don't trill again for re-finding someone within this time
ALERT_SOUND = "mew"                # played when it reaches you (focus session over)...
ALERT_INTERVAL = 1.5               # ...every this many seconds, until you double-tap it
ALERT_TAPS = 2                     # taps needed to stop the alert

# display mode
GIF_DIR = str(ROOT / "assets" / "cat_gifs")  # optional user-supplied diagnostic animations
DISPLAY_STATES = ["sleeping", "greeting", "idle", "focus", "break", "celebration"]
DISPLAY_CYCLE = 5                  # s per animation when auto-cycling
DISPLAY_WINDOW = (480, 320)        # used if fullscreen isn't available
DISPLAY_MIRROR = False             # Direct-facing screen: leave mirroring off
DISPLAY_FLIP = False               # True if the screen is mounted upside down
SHOW_CAT_IN_FOLLOW = True          # follow mode shows the cat on the screen (set False to run without)
SPRITE_DIRS = [str(ROOT / "assets" / "cats")]
FORWARD_PULSE = 0.35               # (park/steer checks only now - following drives continuously)
STEER_GAIN = 0.3                   # how hard it steers toward the person while driving (higher = sharper)
                                   # 0.5 drove an S: the camera is ~0.35 s behind, so strong steering overshoots
STEER_MAX = 0.25                   # inside wheel never fully stops (one wheel alone can't pivot it)
STEER_RATE = 1.0                  # steering changes by at most this much per second: a slow merge, not a swerve
STEER_DEADBAND = 0.12               # |off| below this counts as centred: drive dead straight (no weaving)
AIM_X = 0.25                       # before driving: turn in place until they're within this of centre, then
                                   #  drive straight at them (the diagonal, not an S of curves)
TURN_IN_PLACE_DRIVING_X = 0.7      # already driving: only stop and re-aim if they're this far off
TURN_POWER = 0.75                  # turns in place and edge back-offs need more push than driving
TURN_SLOWDOWN = 0.3                # forward speed drops by up to this fraction while curving, so the turn wins
LOST_TURN_X = 0.3                  # lost them while driving, last seen this far off-centre: turn that way at once
MIN_DUTY = 0.30                    # wheel power below this stalls the motor, so it's treated as stopped
EDGE_BACKOFF = 1.0                 # front edge: reverse until a back edge is seen, or this long at most
BACK_EDGE_FORWARD = 0.5            # back edge: move forward off it this long in total
EDGE_SQUEEZE = 1.5                 # back edge this soon after a front edge = squeezed: just stop
EDGE_REFLEX_TIME = 0.2             # the cliff callback itself reverses this long, at once (no waiting
EDGE_REFLEX_POWER = 0.8            #  for the main loop: braking then reversing ~0.15 s later nearly fell)
EDGE_BACKOFF_POWER = 0.7           # power while backing off an edge after the reflex
LOST_TIMEOUT = 1.5                 # s without a detection before searching
SEARCH = True                      # turn in small steps to look for someone when nobody is seen
FOLLOW_SECONDS = 120               # follow mode stops itself after this
CONFIRM_FRAMES = 2                 # detections needed before "person" is believed (kills one-off false hits)
HOLD_FRAMES = 6                    # missed frames allowed before "nobody" (kills flicker)
YUNET_MODEL = str(ROOT / "assets" / "models" / "face_detection_yunet_2023mar.onnx")
YUNET_SCORE = 0.6                  # YuNet confidence needed (lower = finds more, more false hits)
# Whole-body person detector (NanoDet-Plus, OpenCV Zoo, Apache-2.0): finds you whether or not your face
# is visible. Main detector when the file is next to this script; YuNet is then only a close-up fallback.
PERSON_MODEL = str(ROOT / "assets" / "models" / "person_detection_nanodet_2022nov.onnx")
PERSON_SCORE = 0.35                # NanoDet confidence needed for a person box (0.4 missed close/seated users)
CAM_EXPOSURE_EV = 0.7              # brighten the camera (-8..8, 0 = normal); helps underexposed faces
CONTRAST_RETRY = True              # no face found -> retry on a contrast-boosted copy (CLAHE) - only while searching
CV_THREADS = 2                     # CPU cores OpenCV may use; leave the rest for smooth motor PWM
# -------------------------------------------------


def sfx(name):
    """Play a sound in the background; never blocks or crashes the robot."""
    if sounds is None:
        return
    try:
        sounds.play(name)
    except Exception as e:
        print(f"\n[sound error] {e}")


def throttled():
    """Pi power health. 0x0 = fine."""
    try:
        out = subprocess.run(["vcgencmd", "get_throttled"], capture_output=True, text=True).stdout.strip()
        return out.split("=")[-1]
    except FileNotFoundError:
        return "n/a"


class Cliff:
    """A group of TCRT5000 D0 pins. .edge is True if ANY of them sees no table."""

    def __init__(self, pins):
        pins = pins if isinstance(pins, (tuple, list)) else (pins,)
        # active = edge, so when_activated fires the instant an edge appears
        self.devs = [DigitalInputDevice(p, pull_up=None, active_state=(EDGE_VALUE == 1))
                     for p in pins]

    @property
    def edge(self):
        return any(d.is_active for d in self.devs)

    def raw(self):
        return [int(d.pin.state) for d in self.devs]

    def on_edge(self, fn):
        for d in self.devs:
            d.when_activated = fn

    def close(self):
        for d in self.devs:
            d.close()


class Drive:
    """L298N with ENA/ENB tied to one PWM pin.
    The IN pins are PWM too, so each side can be trimmed (ENA/ENB can't - they're joined)."""

    def __init__(self):
        self.en = PWMOutputDevice(EN, frequency=1000)
        self.left = (PWMOutputDevice(IN1, frequency=500), PWMOutputDevice(IN2, frequency=500))
        self.right = (PWMOutputDevice(IN3, frequency=500), PWMOutputDevice(IN4, frequency=500))
        self.lock = threading.Lock()   # sensor callbacks and the main loop both touch the motors
        self.reflex_until = 0.0        # edge reflex running: every other move/brake is ignored until then
        self.last_lr = (0, 0)          # last wheel directions sent: is it backing up right now?

    def in_reflex(self):
        return time.monotonic() < self.reflex_until

    def cancel_reflex(self):
        self.reflex_until = 0.0

    def reflex(self, left, right, seconds=EDGE_REFLEX_TIME, speed=EDGE_REFLEX_POWER):
        """Edge reflex, called from the cliff callback: drive away from the edge AT ONCE and ignore
        the main loop (it may be mid-drive) for `seconds`, then brake."""
        until = time.monotonic() + seconds
        self.reflex_until = until
        self.wheels(left, right, speed=speed, force=True)

        def done():
            if self.reflex_until == until:        # not cancelled or replaced meanwhile
                self.reflex_until = 0.0
                self.brake()
        threading.Timer(seconds, done).start()

    @staticmethod
    def _set(pins, direction, invert, trim):
        if invert:
            direction = -direction
        pins[0].value = trim if direction > 0 else 0
        pins[1].value = trim if direction < 0 else 0

    def move(self, left, right, speed=SPEED, force=False):
        """left/right: 1 forward, -1 backward, 0 coast."""
        if not force and self.in_reflex():
            return
        # Trims are only for driving straight. Turning in place (wheels opposite) takes the most
        # torque, so both wheels get full power: trimmed pivots just hummed on the 5 V supply.
        pivot = left * right < 0
        self.last_lr = (left, right) if speed else (0, 0)
        with self.lock:
            self._set(self.left, left, LEFT_INVERT, 1.0 if pivot else LEFT_TRIM)
            self._set(self.right, right, RIGHT_INVERT, 1.0 if pivot else RIGHT_TRIM)
            self.en.value = speed if (left or right) else 0

    def wheels(self, left, right, speed=SPEED, force=False):
        """Smooth differential drive: left/right -1..1 (sign = direction, size = power).
        e.g. wheels(0.5, 1.0) = forward while curving left."""
        if not force and self.in_reflex():
            return
        def power(w, trim):
            p = abs(w) * trim * speed
            return 0.0 if p < MIN_DUTY else min(1.0, p)

        pivot = left * right < 0                    # turning in place: no trim (see move())
        self.last_lr = (left, right) if speed else (0, 0)
        with self.lock:
            for pins, w, inv, trim in ((self.left, left, LEFT_INVERT, 1.0 if pivot else LEFT_TRIM),
                                       (self.right, right, RIGHT_INVERT, 1.0 if pivot else RIGHT_TRIM)):
                p = power(w, trim)
                fwd = (w > 0) != inv
                pins[0].value = p if fwd else 0
                pins[1].value = 0 if fwd else p
            self.en.value = 1.0     # speed is set per wheel on the IN pins

    def brake(self, force=False):
        """Active brake: both inputs HIGH + enable on shorts the motors -> stops far faster than coasting."""
        if force:
            self.cancel_reflex()
        elif self.in_reflex():
            return
        self.last_lr = (0, 0)
        with self.lock:
            for p in (*self.left, *self.right):
                p.on()
            self.en.value = 1.0

    def stop(self):
        """Coast (motors off)."""
        self.move(0, 0)

    def close(self):
        self.cancel_reflex()
        self.stop()
        for d in (self.en, *self.left, *self.right):
            d.close()


# ---------------- tests ----------------
def run_check():
    print("=== Quick check ===")
    hc = DistanceSensor(echo=HC_ECHO, trigger=HC_TRIG, max_distance=2.0)
    time.sleep(0.3)
    readings = sorted(hc.distance * 100 for _ in range(5) if time.sleep(0.1) is None)
    cm = readings[len(readings) // 2]
    if cm >= 199:
        print(f"[WARN] HC-SR04: no echo / nothing within 2 m ({cm:.0f} cm) - point it at a wall to confirm")
    else:
        print(f"[PASS] HC-SR04: {cm:.1f} cm")
    hc.close()

    f, b = Cliff(CLIFF_FRONT), Cliff(CLIFF_BACK)
    print(f"[INFO] cliff raw: front={f.raw()} back={b.raw()} "
          f"(edge value is {EDGE_VALUE}; on the table none should be {EDGE_VALUE})")
    for name, dev in (("front", f), ("back", b)):
        print(f"[{'WARN' if dev.edge else 'PASS'}] cliff {name}: {'EDGE seen' if dev.edge else 'table seen'}")
    f.close(); b.close()
    if LIGHT_DO is not None:
        l = DigitalInputDevice(LIGHT_DO, pull_up=None, active_state=True)
        print(f"[INFO] light sensor: {'DARK' if l.value else 'BRIGHT'}")
        l.close()

    try:
        from smbus2 import SMBus
        with SMBus(1) as bus:
            bus.write_byte_data(MPU_ADDR, 0x6B, 0)
            who = bus.read_byte_data(MPU_ADDR, 0x75)
        print(f"[{'PASS' if who == 0x68 else 'WARN'}] MPU6050 WHO_AM_I=0x{who:02X} (expect 0x68)")
    except Exception as e:
        print(f"[FAIL] MPU6050 not reachable: {e}")

    for cmd in ("rpicam-still", "libcamera-still"):
        try:
            r = subprocess.run([cmd, "-o", "/tmp/camera_test.jpg", "-t", "1000", "-n"],
                               capture_output=True)
            print(f"[{'PASS' if r.returncode == 0 else 'FAIL'}] camera ({cmd}) -> /tmp/camera_test.jpg")
            break
        except FileNotFoundError:
            continue
    else:
        print("[FAIL] camera: rpicam-still / libcamera-still not found")

    t = throttled()
    print(f"[{'PASS' if t == '0x0' else 'WARN'}] Pi power flags: {t} (0x0 = no undervoltage)")


def run_watch():
    print(f"Watching (Ctrl+C to stop). Prints events; distance every 0.5 s when within {DETECT_CM} cm.")
    f, b = Cliff(CLIFF_FRONT), Cliff(CLIFF_BACK)
    hc = DistanceSensor(echo=HC_ECHO, trigger=HC_TRIG, max_distance=2.0)
    light = DigitalInputDevice(LIGHT_DO, pull_up=None, active_state=True) if LIGHT_DO is not None else None
    near = fe = be = dark = False
    last = 0.0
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
            elif near and time.time() - last > 0.5:
                log(f"  distance: {cm:.1f} cm")
                last = time.time()
            if f.edge != fe:
                fe = f.edge
                log(f"FRONT CLIFF DETECTED {f.raw()}" if fe else "front cliff clear")
            if b.edge != be:
                be = b.edge
                log(f"BACK CLIFF DETECTED {b.raw()}" if be else "back cliff clear")
            if light is not None and bool(light.value) != dark:
                dark = bool(light.value)
                log("light: DARK" if dark else "light: BRIGHT")
            time.sleep(0.05)
    except KeyboardInterrupt:
        print()


def run_motors():
    print("!! Put the robot on a stand / lift the wheels. Each move lasts 1 second. !!")
    input("Press Enter to start...")
    d = Drive()
    steps = [("left forward", 1, 0), ("left backward", -1, 0),
             ("right forward", 0, 1), ("right backward", 0, -1),
             ("both forward", 1, 1), ("both backward", -1, -1)]
    try:
        for name, l, r in steps:
            print(f"  {name}")
            d.move(l, r)
            time.sleep(1.0)
            d.stop()
            time.sleep(0.5)
    finally:
        d.close()
    print(f"Pi power flags after motors: {throttled()} (0x0 = fine)")


def run_straight():
    print(f"STRAIGHT TEST: drives forward 2 s at SPEED={SPEED}, LEFT_TRIM={LEFT_TRIM}, RIGHT_TRIM={RIGHT_TRIM}.")
    print("  Put it on the floor or a long table, pointing along a straight line (tape / table edge).")
    print("  Edge sensors still brake it. Ctrl+C to stop early.")
    input("Press Enter to start...")
    d = Drive()
    f, b = Cliff(CLIFF_FRONT), Cliff(CLIFF_BACK)
    f.on_edge(d.brake)
    try:
        if not f.edge:
            d.move(1, 1, speed=1.0)
            time.sleep(KICK_TIME)
            d.move(1, 1)
            t_end = time.time() + 2.0
            while time.time() < t_end and not f.edge:
                time.sleep(0.01)
        d.brake()
        time.sleep(0.2)
    except KeyboardInterrupt:
        pass
    finally:
        d.close()
        f.close(); b.close()
    print("Which way did it curve?")
    print("  LEFT  -> left side too weak:  lower RIGHT_TRIM by 0.05 (or raise LEFT_TRIM if it's below 1.0)")
    print("  RIGHT -> right side too weak: lower LEFT_TRIM by 0.05 (or raise RIGHT_TRIM if it's below 1.0)")
    print("  Repeat until it goes straight.")


def run_drive():
    print("DRIVE MODE (real motors). Wheels off the desk for the first run!")
    print(f"  FORWARD | front edge -> BRAKE -> REVERSE {REVERSE_TIME:.1f} s -> STOP {PAUSE_TIME:.1f} s -> FORWARD")
    print("  back edge while reversing -> BRAKE -> STOP -> FORWARD")
    print(f"  Stops after {DRIVE_SECONDS} s or Ctrl+C.")
    if sounds:
        sounds.preload()           # render sounds now, not in the middle of braking
    input("Press Enter to start...")
    d = Drive()
    f, b = Cliff(CLIFF_FRONT), Cliff(CLIFF_BACK)
    hc = DistanceSensor(echo=HC_ECHO, trigger=HC_TRIG, max_distance=2.0)

    lock = threading.Lock()
    s = {"state": "FORWARD", "t": time.time()}

    # sound for each state change (None = silent)
    STATE_SOUND = {"BRAKE": "hiss", "LIFTED": "meow_ask", "OBSTACLE": "trill"}

    def set_state(new, why="", sound=None):
        s["state"], s["t"] = new, time.time()
        print(f"\n{why}-> {new}")
        snd = sound or STATE_SOUND.get(new)
        if snd:
            sfx(snd)

    # These run the instant a sensor sees an edge, independent of the main loop.
    def on_front_edge():
        with lock:
            if s["state"] in ("FORWARD", "OBSTACLE"):
                d.brake()
                set_state("BRAKE", "[front edge] ")

    def on_back_edge():
        with lock:
            if s["state"] == "REVERSE":
                d.brake()
                set_state("STOP", "[back edge] ", sound="mew")

    f.on_edge(on_front_edge)
    b.on_edge(on_back_edge)

    sfx("meow")
    d.move(1, 1)
    print("-> FORWARD")
    t_end = time.time() + DRIVE_SECONDS
    try:
        while time.time() < t_end:
            cm = hc.distance * 100
            fe, be = f.edge, b.edge
            with lock:
                st, dt = s["state"], time.time() - s["t"]
                if fe and be:
                    if st != "LIFTED":
                        d.stop()
                        set_state("LIFTED", "[both edges seen - picked up?] ")
                elif st == "LIFTED":
                    set_state("STOP", "[put down] ")
                elif st == "FORWARD" and fe:               # backup in case a callback was missed
                    d.brake()
                    set_state("BRAKE", "[front edge] ")
                elif st == "BRAKE" and dt >= BRAKE_TIME:
                    d.move(-1, -1)
                    set_state("REVERSE")
                elif st == "REVERSE" and be:               # backup in case a callback was missed
                    d.brake()
                    set_state("STOP", "[back edge] ", sound="mew")
                elif st == "REVERSE" and dt >= REVERSE_TIME:
                    d.brake()
                    set_state("STOP", "[reverse done] ")
                elif st == "STOP" and dt >= PAUSE_TIME and not fe:
                    d.move(1, 1)
                    set_state("FORWARD")
                elif st == "FORWARD" and cm < OBSTACLE_CM:
                    d.brake()
                    set_state("OBSTACLE", f"[obstacle at {cm:.1f} cm] ")
                elif st == "OBSTACLE" and cm >= OBSTACLE_CM + 5:
                    d.move(1, 1)
                    set_state("FORWARD", "[clear] ")
                st = s["state"]
            print(f"{st:9s} front_edge={fe!s:5} back_edge={be!s:5} dist={cm:6.1f} cm   ", end="\r", flush=True)
            time.sleep(0.02)
    except KeyboardInterrupt:
        pass
    finally:
        d.close()
        f.close(); b.close(); hc.close()
        sfx("purr")
        print(f"\nStopped. Pi power flags: {throttled()} (0x0 = fine)")


def run_imu():
    from smbus2 import SMBus
    print("MPU6050: tilt and tap the board. Ctrl+C to stop. (use 'tap' mode for tap sounds)")
    with SMBus(1) as bus:
        bus.write_byte_data(MPU_ADDR, 0x6B, 0)

        def word(reg):
            hi, lo = bus.read_i2c_block_data(MPU_ADDR, reg, 2)
            v = (hi << 8) | lo
            return v - 65536 if v > 32767 else v

        try:
            while True:
                ax, ay, az = (word(r) / 16384.0 for r in (0x3B, 0x3D, 0x3F))
                mag = (ax ** 2 + ay ** 2 + az ** 2) ** 0.5
                tap = "  <-- TAP" if abs(mag - 1.0) > 0.5 else ""
                print(f"ax={ax:+.2f} ay={ay:+.2f} az={az:+.2f} |a|={mag:.2f}{tap}   ", end="\r", flush=True)
                time.sleep(0.05)
        except KeyboardInterrupt:
            print()


class TapDetector:
    """Counts taps from the MPU6050. Call update() every few ms.

    A tap = a SHORT spike away from a slow-moving baseline (the baseline follows gravity/tilt).
    Sustained deviations (robot rocking after a stop, tilting, vibration) are ignored, and the
    threshold is raised above the background shaking measured by calibrate()."""

    def __init__(self, bus):
        self.bus = bus
        bus.write_byte_data(MPU_ADDR, 0x6B, 0x00)   # wake up
        bus.write_byte_data(MPU_ADDR, 0x1A, 0x00)   # low-pass filter off -> sharp tap spikes survive
        bus.write_byte_data(MPU_ADDR, 0x1C, 0x08)   # +-4 g range so hard taps don't clip
        self.base = None
        self.count = 0
        self.last_tap = 0.0
        self.mute_until = 0.0
        self.spike_start = None
        self.threshold = TAP_THRESHOLD
        self.noise = 0.0

    def accel(self):
        d = self.bus.read_i2c_block_data(MPU_ADDR, 0x3B, 6)
        out = []
        for i in (0, 2, 4):
            v = (d[i] << 8) | d[i + 1]
            out.append((v - 65536 if v > 32767 else v) / 8192.0)   # 8192 LSB/g at +-4 g
        return out

    def calibrate(self, seconds=TAP_CALIBRATE):
        """Measure resting position + background shaking; set the threshold above it."""
        samples = []
        t_end = time.time() + seconds
        while time.time() < t_end:
            samples.append(self.accel())
            time.sleep(0.002)
        n = len(samples)
        self.base = [sum(s_[k] for s_ in samples) / n for k in range(3)]
        self.noise = max(sum((x - b) ** 2 for x, b in zip(s_, self.base)) ** 0.5 for s_ in samples)
        self.threshold = min(TAP_MAX_THRESHOLD, max(TAP_THRESHOLD, self.noise * TAP_NOISE_MULT))
        self.count, self.spike_start = 0, None
        return self.noise, self.threshold

    def mute(self, seconds):
        """Ignore taps for a while (e.g. while our own speaker shakes the board)."""
        self.mute_until = max(self.mute_until, time.time() + seconds)

    def update(self):
        """Returns (tapped_now, finished_group_size). finished_group_size is 0 until a group ends."""
        now = time.time()
        a = self.accel()
        if self.base is None:
            self.base = a
        dev = sum((x - b) ** 2 for x, b in zip(a, self.base)) ** 0.5

        tapped = False
        if dev > self.threshold:
            if self.spike_start is None:
                self.spike_start = now
            elif now - self.spike_start > TAP_MAX_LEN:
                # too long to be a tap: the robot moved/tilted/settled -> accept it as the new resting position
                self.base = a
                self.spike_start = None
        else:
            if self.spike_start is not None:
                short = now - self.spike_start <= TAP_MAX_LEN
                self.spike_start = None
                if short and now - self.last_tap > TAP_DEBOUNCE and now > self.mute_until:
                    self.count += 1
                    self.last_tap = now
                    tapped = True
            self.base = [b + 0.02 * (x - b) for x, b in zip(a, self.base)]   # follow slow drift

        if self.count and now - self.last_tap > TAP_WINDOW:
            n, self.count = self.count, 0
            return tapped, n
        return tapped, 0


def sound_playing():
    return bool(sounds and sounds._proc and sounds._proc.poll() is None)


def run_tap():
    from smbus2 import SMBus
    print("TAP TEST: tap the robot/desk near it. Ctrl+C to stop.")
    for n, name in sorted(TAP_ACTIONS.items()):
        print(f"  {n} taps -> {name}")
    print(f"  (threshold {TAP_THRESHOLD} g - lower it if taps are missed, raise it if it triggers by itself)")
    if sounds:
        sounds.preload()
    with SMBus(1) as bus:
        td = TapDetector(bus)
        print(f"Keep still {TAP_CALIBRATE:.0f} s (measuring background shaking)...")
        noise, thr = td.calibrate()
        print(f"  background {noise:.3f} g -> tap threshold {thr:.2f} g. Tap away!")
        try:
            while True:
                if sound_playing():
                    td.mute(0.5)                    # speaker vibration would look like taps
                tapped, n = td.update()
                if tapped:
                    print(f"  tap {td.count}", flush=True)
                if n:
                    action = TAP_ACTIONS.get(n)
                    print(f"{n} tap{'s' if n > 1 else ''} -> {action or 'nothing'}\n")
                    if action:
                        sfx(action)
                        td.mute(0.5)
                time.sleep(0.002)                   # ~300-400 reads/s so short taps aren't missed
        except KeyboardInterrupt:
            print()


class Camera:
    """Pi camera via Picamera2 (falls back to OpenCV VideoCapture). frame() returns a BGR image."""

    def __init__(self):
        import cv2
        self.cv2 = cv2
        self.picam = self.cap = None
        try:
            from picamera2 import Picamera2
            self.picam = Picamera2()
            # "RGB888" in Picamera2 is stored B,G,R in memory = what OpenCV expects
            try:   # binned full-sensor mode = widest view, so people off to the side are still in frame
                cfg = self.picam.create_preview_configuration(
                    main={"size": (CAM_W, CAM_H), "format": "RGB888"}, sensor={"output_size": (2304, 1296)})
            except Exception:
                cfg = self.picam.create_preview_configuration(main={"size": (CAM_W, CAM_H), "format": "RGB888"})
            self.picam.configure(cfg)
            self.picam.start()
            try:
                self.picam.set_controls({"AfMode": 2})   # continuous autofocus (Camera Module 3 / IMX708)
            except Exception:
                pass                                     # camera without autofocus - fine
            try:
                self.picam.set_controls({"ExposureValue": float(CAM_EXPOSURE_EV)})
            except Exception:
                pass
            time.sleep(0.5)
        except Exception as e:
            cause = f"{e} {e.__cause__ or ''}"
            if "busy" in cause.lower():
                raise RuntimeError(
                    "camera is BUSY - another program is using it (an old diagnostics.py run, rpicam-hello...).\n"
                    "  find it:  ps aux | grep -E 'python3|rpicam' | grep -v grep\n"
                    "  stop it:  kill <PID>   (always quit tests with Ctrl+C, not Ctrl+Z)") from None
            print(f"[camera] Picamera2 not available ({e}); trying OpenCV VideoCapture(0)")
            self.picam = None
            self.cap = cv2.VideoCapture(0)
            self.cap.set(cv2.CAP_PROP_FRAME_WIDTH, CAM_W)
            self.cap.set(cv2.CAP_PROP_FRAME_HEIGHT, CAM_H)
            if not self.cap.isOpened():
                raise RuntimeError("no camera found - run 'python3 scripts/hardware/diagnostics.py camera' to check it")

    def frame(self, fresh=False):
        """fresh=True throws away buffered frames, so the image is from AFTER the robot stopped."""
        if fresh:
            for _ in range(2):
                self._grab()
        return self._grab()

    def _grab(self):
        if self.picam:
            f = self.picam.capture_array()
        else:
            ok, f = self.cap.read()
            if not ok:
                return None
            f = self.cv2.resize(f, (CAM_W, CAM_H))
        if CAM_ROTATE_180:
            f = self.cv2.rotate(f, self.cv2.ROTATE_180)
        if CAM_MIRROR:
            f = self.cv2.flip(f, 1)
        return f

    def close(self):
        if self.picam:
            self.picam.stop()
            self.picam.close()
        if self.cap:
            self.cap.release()


class NanoDetPerson:
    """NanoDet-Plus-m 416x416 through cv2.dnn, COCO class 0 = person only (same code as the project's
    hardware.py). detect(frame) -> [(x, y, w, h, score)] biggest first. ~0.35 s/frame on a warm Pi 4."""
    STRIDES, SIZE, REG_MAX = (8, 16, 32, 64), 416, 7

    def __init__(self, path, threshold=PERSON_SCORE):
        import cv2
        import numpy as np
        self.cv2, self.np = cv2, np
        self.net = cv2.dnn.readNet(path)
        self.threshold = threshold
        self.mean = np.array([103.53, 116.28, 123.675], np.float32)
        self.std = np.array([57.375, 57.12, 58.395], np.float32)
        self.project = np.arange(self.REG_MAX + 1, dtype=np.float32)
        self.anchors = []
        for s in self.STRIDES:
            n = self.SIZE // s
            xv, yv = np.meshgrid(np.arange(n) * s, np.arange(n) * s)
            self.anchors.append(np.column_stack((xv.ravel() + 0.5 * (s - 1), yv.ravel() + 0.5 * (s - 1))))

    def detect(self, frame):
        cv2, np = self.cv2, self.np
        h, w = frame.shape[:2]
        scale = self.SIZE / max(h, w)                # letterbox: keep the aspect ratio, pad bottom/right
        nh, nw = int(round(h * scale)), int(round(w * scale))
        canvas = np.zeros((self.SIZE, self.SIZE, 3), np.float32)
        canvas[:nh, :nw] = cv2.resize(frame, (nw, nh))
        self.net.setInput(cv2.dnn.blobFromImage((canvas - self.mean) / self.std))
        outs = self.net.forward(self.net.getUnconnectedOutLayersNames())
        boxes, scores = [], []
        for stride, cls, reg, anchors in zip(self.STRIDES, outs[::2], outs[1::2], self.anchors):
            person = cls.reshape(-1, cls.shape[-1])[:, 0]
            keep = person > self.threshold
            if not keep.any():
                continue
            reg = reg.reshape(-1, 4, self.REG_MAX + 1)[keep]
            e = np.exp(reg - reg.max(axis=2, keepdims=True))
            d = (e / e.sum(axis=2, keepdims=True)) @ self.project * stride
            a = anchors[keep]
            x1, y1 = a[:, 0] - d[:, 0], a[:, 1] - d[:, 1]
            boxes += np.column_stack((x1, y1, a[:, 0] + d[:, 2] - x1, a[:, 1] + d[:, 3] - y1)).tolist()
            scores += person[keep].tolist()
        if not boxes:
            return []
        found = []
        for i in np.array(cv2.dnn.NMSBoxes(boxes, scores, self.threshold, 0.6)).ravel():
            x, y, bw, bh = (max(0.0, v / scale) for v in boxes[i])
            found.append((int(x), int(y), int(min(bw, w - x)), int(min(bh, h - y)), float(scores[i])))
        return sorted(found, key=lambda b: b[2] * b[3], reverse=True)


class PersonDetector:
    """NanoDet whole-body person first (works with your face out of view), YuNet face at half size as a
    close-up fallback. Without the NanoDet file: YuNet face + Haar side-face / upper-body as before."""

    def __init__(self):
        import cv2
        self.cv2 = cv2
        cv2.setNumThreads(CV_THREADS)          # don't starve the motor PWM / sensor threads
        self.retry = True                      # contrast-boost retry on/off (follow turns it off while driving)
        self.yunet = None
        self.person = None
        if os.path.exists(PERSON_MODEL):
            try:
                self.person = NanoDetPerson(PERSON_MODEL)
            except Exception as e:
                print(f"[detector] person model failed to load ({e}); using faces")
        else:
            print("[detector] person model not found - using face detection (loses you when you look away)")
        ver = tuple(int(x) for x in cv2.__version__.split(".")[:2])
        if os.path.exists(YUNET_MODEL) and hasattr(cv2, "FaceDetectorYN") and ver >= (4, 8):
            try:
                self.yunet = cv2.FaceDetectorYN.create(YUNET_MODEL, "", (CAM_W, CAM_H), YUNET_SCORE, 0.3, 50)
            except Exception as e:
                print(f"[detector] YuNet failed to load ({e}); using Haar")
        elif not os.path.exists(YUNET_MODEL):
            print("[detector] YuNet model not found - using basic Haar detector (less reliable)")
        else:
            print(f"[detector] OpenCV {cv2.__version__} too old for YuNet (needs 4.8+); using Haar")
        self.clahe = cv2.createCLAHE(clipLimit=2.5, tileGridSize=(8, 8))
        if self.person is not None:
            self.face = self.profile = self.upper = None
            print(f"[detector] using NanoDet person detector{' + YuNet close-up fallback' if self.yunet else ''}")
            return
        self.face = self._load("haarcascade_frontalface_default.xml")
        self.profile = self._load("haarcascade_profileface.xml")      # side-on faces
        self.upper = self._load("haarcascade_upperbody.xml")
        if self.yunet is None and self.face is None and self.upper is None:
            raise RuntimeError("Haar cascade files not found - run: sudo apt install opencv-data")
        print(f"[detector] using {'YuNet (DNN) + Haar upper-body fallback' if self.yunet else 'Haar cascades'}")

    def _load(self, name):
        dirs = []
        if hasattr(self.cv2, "data"):
            dirs.append(self.cv2.data.haarcascades)
        dirs += ["/usr/share/opencv4/haarcascades", "/usr/share/opencv/haarcascades",
                 "/usr/local/share/opencv4/haarcascades"]
        for d in dirs:
            path = os.path.join(d, name)
            if os.path.exists(path):
                c = self.cv2.CascadeClassifier(path)
                if not c.empty():
                    return c
        return None

    def detect(self, frame):
        """Returns (x, y, w, h, kind) of the biggest person found, or None. kind: person/face/side/body."""
        cv2 = self.cv2
        if self.person is not None:
            people = self.person.detect(frame)
            if people:
                return (*people[0][:4], "person")
            if self.yunet is None:
                return None
            h, w = frame.shape[:2]                 # close-up fallback (body cut off): YuNet at half size, ~40 ms
            self.yunet.setInputSize((w // 2, h // 2))
            _, faces = self.yunet.detect(cv2.resize(frame, (w // 2, h // 2)))
            if faces is not None and len(faces):
                x, y, fw, fh = (2 * v for v in max(faces, key=lambda f: f[2] * f[3])[:4])
                return int(x), int(y), int(fw), int(fh), "face"
            return None
        if self.yunet is not None:
            h, w = frame.shape[:2]
            self.yunet.setInputSize((w, h))
            tries = [frame, self.boost(frame)] if CONTRAST_RETRY and self.retry else [frame]
            for img in tries:
                _, faces = self.yunet.detect(img)
                if faces is not None and len(faces):
                    x, y, fw, fh = max(faces, key=lambda f: f[2] * f[3])[:4]
                    return int(x), int(y), int(fw), int(fh), "face"
        gray = self.clahe.apply(cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY))
        if self.yunet is None and self.face is not None:
            boxes = self.face.detectMultiScale(gray, scaleFactor=1.10, minNeighbors=4, minSize=(24, 24))
            if len(boxes):
                x, y, w, h = max(boxes, key=lambda bx: bx[2] * bx[3])
                return int(x), int(y), int(w), int(h), "face"
        if self.profile is not None:
            # the profile cascade only knows one side, so also look at the mirrored image
            W = gray.shape[1]
            for flipped in (False, True):
                g = cv2.flip(gray, 1) if flipped else gray
                boxes = self.profile.detectMultiScale(g, scaleFactor=1.10, minNeighbors=4, minSize=(24, 24))
                if len(boxes):
                    x, y, w, h = max(boxes, key=lambda bx: bx[2] * bx[3])
                    if flipped:
                        x = W - x - w
                    return int(x), int(y), int(w), int(h), "side"
        for kind, casc, scale, nb, mn in (("body", self.upper, 1.10, 3, (60, 60)),):
            if casc is None:
                continue
            boxes = casc.detectMultiScale(gray, scaleFactor=scale, minNeighbors=nb, minSize=mn)
            if len(boxes):
                x, y, w, h = max(boxes, key=lambda bx: bx[2] * bx[3])
                return int(x), int(y), int(w), int(h), kind
        return None

    def boost(self, frame):
        """Local contrast boost on brightness only (colors unchanged): brings out faces in shadow."""
        cv2 = self.cv2
        lab = cv2.cvtColor(frame, cv2.COLOR_BGR2LAB)
        l, a, b = cv2.split(lab)
        return cv2.cvtColor(cv2.merge((self.clahe.apply(l), a, b)), cv2.COLOR_LAB2BGR)

    @staticmethod
    def offset(hit):
        """-1 = far left of the image, 0 = center, +1 = far right."""
        x, _, w, _, _ = hit
        return (x + w / 2) / CAM_W * 2 - 1


class Tracker:
    """Smooths detections over time so one missed (or one bogus) frame doesn't flip the answer.
    A person must be seen CONFIRM_FRAMES times to count, and stays 'seen' through HOLD_FRAMES misses."""

    def __init__(self):
        self.box = None
        self.kind = None
        self.hits = 0
        self.misses = HOLD_FRAMES + 1

    def update(self, hit):
        if hit:
            x, y, w, h, self.kind = hit
            if self.box is None:
                self.box = [x, y, w, h]
            else:                                    # glide toward the new box -> steadier steering
                self.box = [0.5 * o + 0.5 * n for o, n in zip(self.box, (x, y, w, h))]
            self.hits += 1
            self.misses = 0
        else:
            self.misses += 1
            if self.misses > HOLD_FRAMES:
                self.box, self.hits = None, 0
        if self.box is not None and self.hits >= CONFIRM_FRAMES:
            x, y, w, h = self.box
            return int(x), int(y), int(w), int(h), self.kind
        return None

    def confirm(self):
        """Another sensor agrees -> accept the current (unconfirmed) sighting now."""
        if self.box is None:
            return None
        self.hits = max(self.hits, CONFIRM_FRAMES)
        x, y, w, h = self.box
        return int(x), int(y), int(w), int(h), self.kind


def run_detect():
    import cv2
    print("DETECT TEST (motors OFF). Sit in front of the camera. Ctrl+C to stop.")
    print("  Annotated frame saved to /tmp/detect.jpg every second (green = smoothed, red = raw this frame).")
    cam, det, trk = Camera(), PersonDetector(), Tracker()
    n, t0, last_save = 0, time.time(), 0.0
    try:
        while True:
            f = cam.frame()
            if f is None:
                continue
            raw = det.detect(f)
            hit = trk.update(raw)
            n += 1
            fps = n / (time.time() - t0)
            if raw:
                rx, ry, rw, rh, _ = raw
                cv2.rectangle(f, (rx, ry), (rx + rw, ry + rh), (0, 0, 255), 1)   # red = this frame
            if hit:
                x, y, w, h, kind = hit
                off = det.offset(hit)
                side = "LEFT" if off < -CENTER_DEADBAND else "RIGHT" if off > CENTER_DEADBAND else "CENTER"
                msg = f"{kind:4s} {side:6s} x={off:+.2f} size={w / CAM_W:.2f}{'' if raw else ' (held)'}"
                cv2.rectangle(f, (x, y), (x + w, y + h), (0, 255, 0), 2)
            else:
                msg = "nobody"
            print(f"{msg:52s} {fps:4.1f} fps", end="\r", flush=True)
            if time.time() - last_save > 1.0:
                cv2.imwrite("/tmp/detect.jpg", f)
                last_save = time.time()
    except KeyboardInterrupt:
        print()
    finally:
        cam.close()


def calibrate_steering(cam, pulse):
    """Turn a little each way and watch which way the camera view slides.

    Turning toward the LEFT makes the scene slide RIGHT in the image - exactly what a person on the
    left of the image needs to get to the center. Returns the (left, right) wheel command that does that.
    Measured, so it doesn't matter how the camera or motors are mounted/wired."""
    import cv2
    import numpy as np
    win = cv2.createHanningWindow((CAM_W, CAM_H), cv2.CV_32F)

    def gray():
        return np.float32(cv2.cvtColor(cam.frame(fresh=True), cv2.COLOR_BGR2GRAY))

    print("[steering] checking turn direction - the robot will wiggle left/right twice...")
    shifts = []
    for cmd in ((-1, 1), (1, -1), (-1, 1), (1, -1)):
        a = gray()
        pulse(*cmd, TURN_PULSE)
        time.sleep(0.25)
        b = gray()
        (dx, _), _ = cv2.phaseCorrelate(a, b, win)
        shifts.append(dx if cmd == (-1, 1) else -dx)      # express everything as "what (-1,1) does"
    shifts.sort()
    px = (shifts[1] + shifts[2]) / 2                      # middle two = ignore one bad reading each side
    agree = all(sv > 0 for sv in shifts) or all(sv < 0 for sv in shifts)
    print(f"[steering] (-1,1) slides the view {px:+.1f} px per turn (readings {[round(v, 1) for v in shifts]})")

    if abs(px) < 3:
        print("[steering] the view barely moved: turns are too weak, or the camera sees a blank wall.")
        print("           raise TURN_PULSE / KICK_TIME if the robot hardly rotated. Using TURN_INVERT setting.")
        cmd = (1, -1) if TURN_INVERT else (-1, 1)
    else:
        if not agree:
            print("[steering] readings disagree a bit (people moving?) - going with the average")
        cmd = (-1, 1) if px > 0 else (1, -1)
        print(f"[steering] person on the left -> wheels {cmd}  (same as TURN_INVERT = {cmd == (1, -1)})")
    return cmd


def run_steer():
    print("STEERING CHECK (real motors, small turns). Point the camera at something with detail, not a blank wall.")
    input("Press Enter to start...")
    cam = Camera()
    d = Drive()

    def pulse(l, r, seconds):
        d.move(l, r, speed=1.0)
        time.sleep(min(KICK_TIME, seconds))
        if seconds > KICK_TIME:
            d.move(l, r, speed=FOLLOW_SPEED)
            time.sleep(seconds - KICK_TIME)
        d.brake()

    try:
        calibrate_steering(cam, pulse)
    finally:
        d.close()
        cam.close()


def alert_until_tap():
    """Focus session over: repeat ALERT_SOUND until someone taps the robot ALERT_TAPS times."""
    import select
    print(f"[focus session over] alerting until you tap the robot {ALERT_TAPS}x (Ctrl+C to quit)")
    td = None
    bus = None
    try:
        from smbus2 import SMBus
        bus = SMBus(1)
        td = TapDetector(bus)
        time.sleep(0.5)                          # let the robot stop rocking after braking
        noise, thr = td.calibrate()              # measure the board's background shaking
        print(f"[alert] background shaking {noise:.3f} g -> tap threshold {thr:.2f} g")
    except Exception as e:
        print(f"[alert] tap sensor not available ({e}) - press Enter instead")
    last = -1e9
    try:
        while True:
            now = time.time()
            if now - last >= ALERT_INTERVAL:
                sfx(ALERT_SOUND)
                last = now
            if td is not None:
                if sound_playing():
                    td.mute(0.5)                 # our own speaker shakes the board
                tapped, n = td.update()
                if tapped:
                    print(f"  tap {td.count}", flush=True)
                if ALERT_TAPS <= n <= ALERT_TAPS + 1:  # a double tap (a sloppy triple is OK too)
                    break
                if n:
                    why = "too many - treated as shaking, not taps" if n > ALERT_TAPS + 1 else f"need {ALERT_TAPS}"
                    print(f"  ({n} tap{'s' if n > 1 else ''} - {why})")
                time.sleep(0.002)
            else:
                if select.select([sys.stdin], [], [], 0.1)[0]:
                    sys.stdin.readline()
                    break
        print("[acknowledged] stopping")
        sfx("purr")
    finally:
        if bus is not None:
            bus.close()


def run_follow():
    print("FOLLOW MODE (real motors). Hand ready on the first run!")
    print(f"  finds a person -> moves toward them (turning if they're off to the side) -> stops at {FOLLOW_TARGET_CM} cm")
    print("  reaches you (25 cm / loses you up close / faces you at an edge) -> stops and alerts")
    print(f"  until you tap it {ALERT_TAPS}x. Ctrl+C to stop.")
    if sounds:
        sounds.preload()
    cam, det, trk = Camera(), PersonDetector(), Tracker()
    screen = start_cat_screen()

    def show(state, hold=0.0):
        if screen:
            screen.show(state, hold)

    show("waking")
    input("Press Enter to start...")
    d = Drive()
    f, b = Cliff(CLIFF_FRONT), Cliff(CLIFF_BACK)
    hc = DistanceSensor(echo=HC_ECHO, trigger=HC_TRIG, max_distance=2.0)

    front_hit = threading.Event()
    back_hit = threading.Event()
    front_at = [-1e9]                               # when the last front edge fired

    # Safety first: these brake the instant a sensor sees an edge, whatever the main loop is doing.
    def on_front_edge():
        if b.edge:
            d.brake(force=True)                     # edges front and back: lifted, just stop
        else:
            d.reflex(-1, -1)                        # reverse off it this instant
        front_at[0] = time.monotonic()
        front_hit.set()

    def on_back_edge():
        if f.edge:
            d.brake(force=True)                     # edges front and back: lifted, just stop
        elif (d.last_lr[0] < 0 and d.last_lr[1] < 0 and not d.in_reflex()
              and time.monotonic() - front_at[0] > EDGE_SQUEEZE):   # not squeezed between two edges
            d.reflex(1, 1)                          # was backing into it: forward off it this instant
            back_hit.set()                          #  (same as a front edge, mirrored)
        else:
            d.brake(force=True)                     # e.g. a front-edge reverse that reached a back edge

    f.on_edge(on_front_edge)
    b.on_edge(on_back_edge)

    def pulse(l, r, seconds, power=None):
        """Move briefly then brake - the camera gets a still frame and edges get re-checked."""
        if (l > 0 or r > 0) and f.edge:
            return
        if (l < 0 or r < 0) and b.edge:
            return
        d.move(l, r, speed=1.0)                      # kick: full power to get the wheels turning
        time.sleep(min(KICK_TIME, seconds))
        if seconds > KICK_TIME:
            # driving forward: follow speed; turning in place / backing off an edge: more push
            d.move(l, r, speed=power if power is not None else FOLLOW_SPEED if (l > 0 and r > 0)
                   else EDGE_BACKOFF_POWER if (l < 0 and r < 0) else max(FOLLOW_SPEED, TURN_POWER))
            end = time.monotonic() + seconds - KICK_TIME
            while time.monotonic() < end:           # stop early at an edge in the direction it's moving
                if (l < 0 and r < 0 and (b.edge or back_hit.is_set())) or (l > 0 and r > 0 and f.edge):
                    break
                time.sleep(0.01)
        d.brake()

    last_seen = 0.0
    last_off = 0.0         # where the person was last seen in the image (-1 left .. +1 right)
    lost_turned = False    # already turned toward where they vanished
    last_fresh = 0.0       # last frame with a real detection (not the tracker holding the old box)
    last_found_sound = -1e9
    stay = None            # "edge" = hit an edge: no more driving forward, just find + face them
    approached = False     # has it driven toward someone yet?
    reached = None         # set when the robot has reached the person -> alert until double tap
    stay_since = 0.0
    faced = False          # after an edge: have we turned to face them yet?
    status = "SEARCH"
    moved = True           # robot just moved -> next frame must be fresh
    toward_left = calibrate_steering(cam, pulse)   # wheel command that brings a person on the LEFT to center
    show("searching")
    turn_sign = 1 if toward_left == (-1, 1) else -1 # +1: slowing the LEFT wheel turns toward image-left
    driving = False                                 # currently rolling (no kick needed)
    steer_now, steer_at = 0.0, time.time()          # eased steering while driving (see STEER_RATE)
    looks_left = SEARCH_LOOKS
    edge_times = []
    t_end = time.time() + FOLLOW_SECONDS
    sfx("meow")

    turn = {"boost": 1.0, "from": None}   # learned turn-length multiplier, x when the last turn started

    def learn_turn(off):
        """Fresh sighting after a turn: adapt the turn length to what that turn actually did."""
        before, turn["from"] = turn["from"], None
        if before is None:
            return
        if before * off < 0 and abs(off) > TURN_CENTRED:
            turn["boost"] = max(TURN_BOOST_MIN, turn["boost"] * TURN_BOOST_DOWN)
            print(f"\n[turn overshot {before:+.2f} -> {off:+.2f}: turns x{turn['boost']:.2f}]")
        elif abs(off - before) < TURN_NO_MOVE:
            turn["boost"] = min(TURN_BOOST_MAX, turn["boost"] * TURN_BOOST_UP)
            print(f"\n[turn didn't move the robot: turns x{turn['boost']:.2f}]")

    def face_turn(off):
        """Small turn in place toward the person (length scaled by the learned boost)."""
        t = TURN_PULSE_MIN + (TURN_PULSE - TURN_PULSE_MIN) * min(1.0, max(0.0, abs(off) - FACE_DEADBAND) / (1 - FACE_DEADBAND))
        l, r = toward_left if off < 0 else (-toward_left[0], -toward_left[1])
        turn["from"] = off
        pulse(l, r, t * turn["boost"])
        trk.__init__()
        trk.hits = CONFIRM_FRAMES - 1

    search_dir = [1]   # +1 / -1: which way to spin; set toward where the person was last seen
    sonar_bonus = [False]  # extra looks granted by the distance sensor this search turn

    def search_step():
        l, r = (1, -1) if search_dir[0] > 0 else (-1, 1)
        sonar_bonus[0] = False
        pulse(l, r, SEARCH_PULSE)
        time.sleep(SEARCH_SETTLE)

    # start-up peek, after the first look straight ahead: (wheels, frames to look) =
    # one side, back to centre, other side, back to centre. Cleared the moment someone is seen.
    peek = [((-1, 1), PEEK_LOOKS), ((1, -1), 0), ((1, -1), PEEK_LOOKS), ((-1, 1), 0)]

    try:
        while time.time() < t_end:
            if f.edge and b.edge:
                d.stop()
                driving = False
                status = "LIFTED"
                print(f"{status:9s}{'':45s}", end="\r", flush=True)
                time.sleep(0.1)
                continue

            if back_hit.is_set():
                back_hit.clear()
                print(f"\n[back edge] sensors front L,R={f.raw()} back L,R={b.raw()} -> forward off it")
                while d.in_reflex():                  # the cliff callback is already moving it forward
                    time.sleep(0.01)
                pulse(1, 1, max(0.0, BACK_EDGE_FORWARD - EDGE_REFLEX_TIME), power=EDGE_BACKOFF_POWER)
                driving = False
                moved = True
                continue

            if front_hit.is_set():
                front_hit.clear()
                now = time.time()
                driving = False
                edge_times = [t for t in edge_times if now - t < 5] + [now]
                print(f"\n[front edge] sensors front L,R={f.raw()} back L,R={b.raw()} -> back off, face the person, stay")
                if len(edge_times) >= EDGE_STUCK_COUNT:
                    d.brake()
                    sfx("error")
                    print("\n[STUCK] front edge keeps triggering. Check: is a front sensor hanging over the edge,")
                    print("        too high (>1 cm), or over a dark/shiny surface? Run 'watch' mode to see.")
                    break
                show("edge", hold=1.5)
                if len(edge_times) == 1:
                    sfx("hiss")
                while d.in_reflex():                  # the cliff callback is already reversing
                    time.sleep(0.01)
                pulse(-1, -1, max(0.0, EDGE_BACKOFF - EDGE_REFLEX_TIME))
                if stay != "edge":
                    stay, stay_since, faced = "edge", now, False
                moved = True
                trk.__init__()
                continue

            frame = cam.frame(fresh=moved)
            moved = False
            if frame is None:
                continue
            det.retry = not driving                       # the extra contrast pass only while searching/looking
            raw = det.detect(frame)
            hit = trk.update(raw)
            cm = hc.distance * 100
            now = time.time()
            sonar_sees = cm < SONAR_PERSON_CM
            if raw and not hit and stay is None:
                if sonar_sees and abs(det.offset(raw)) < SONAR_AHEAD_X:
                    hit = trk.confirm()                    # camera glimpse + distance sensor agree: it's them
                    print(f"\n[camera + distance sensor agree: {raw[4]} at {cm:.0f} cm]")
                else:
                    looks_left = max(looks_left, MAYBE_LOOKS)  # possible sighting: hold still and confirm it
            elif not raw and stay is None and not approached and sonar_sees and looks_left > 0 and not sonar_bonus[0]:
                looks_left += SEARCH_LOOKS                     # something ahead: look a bit longer (once per turn,
                sonar_bonus[0] = True                          #  so a wall in front can't stall the search)

            if hit:
                peek.clear()                              # someone's there: skip the rest of the peek
                if now - last_seen > LOST_TIMEOUT and stay is None and now - last_found_sound > FOUND_SOUND_GAP:
                    print(f"\n[found {hit[4]}]")
                    sfx("trill")
                    show("found", hold=1.5)
                    last_found_sound = now
                last_seen = now
                looks_left = SEARCH_LOOKS
                off = det.offset(hit)
                last_off, lost_turned = off, False
                if raw:
                    last_fresh = now
                    learn_turn(off)
                # remember which side they were on: if lost, search that way first
                l0, r0 = toward_left if off < 0 else (-toward_left[0], -toward_left[1])
                search_dir[0] = 1 if (l0, r0) == (1, -1) else -1
                size = hit[2] / CAM_W
                info = f"x={off:+.2f} size={size:.2f}"

                if stay:
                    # STAY: never drive forward again; just keep facing them
                    if abs(off) > FACE_DEADBAND and not raw:
                        status = "CHECK"                  # only a held box: never turn on it, look again
                        d.brake()
                    elif abs(off) > FACE_DEADBAND:
                        status = "FACE"
                        face_turn(off)
                        moved = True
                    else:
                        status = "STAY"
                        d.brake()
                        if stay == "edge" and not faced:
                            reached = f"at the edge, facing the person (x={off:+.2f})"
                            break
                    driving = False
                else:
                    by_sonar = cm < FOLLOW_TARGET_CM
                    by_face = ((hit[4] in ("face", "side") and size > FACE_CLOSE_FRAC)    # Haar body boxes are always big
                               or (hit[4] == "person" and size > PERSON_CLOSE_FRAC))
                    if by_sonar or by_face:
                        d.brake()
                        driving = False
                        why = f"distance {cm:.0f} cm" if by_sonar else f"face size {size:.2f}"
                        reached = f"arrived: {why}"
                        break
                    elif f.edge:
                        status = "AT EDGE"
                        d.brake()
                        driving = False
                    elif not raw and now - last_fresh > STALE_DRIVE:
                        status = "CHECK"                  # driving on an old box: stop for a sharp frame
                        d.brake()
                        driving = False
                    elif raw and abs(off) > (TURN_IN_PLACE_DRIVING_X if driving else AIM_X):
                        status = "AIM"                    # face them first, then drive straight at them
                        d.brake()
                        driving = False
                        face_turn(off)
                        moved = True
                    else:
                        # drive forward, gently curving toward them: inside wheel slows, never reverses
                        aim = 0.0 if abs(off) < STEER_DEADBAND else off
                        target = max(-STEER_MAX, min(STEER_MAX, aim * STEER_GAIN)) * turn_sign
                        if not driving:                   # start straight, then ease into the curve
                            steer_now, steer_at = 0.0, now
                        step = STEER_RATE * max(0.0, min(0.5, now - steer_at))
                        steer_now += max(-step, min(step, target - steer_now))
                        steer_at = now
                        steer = steer_now
                        forward = 1 - TURN_SLOWDOWN * abs(steer)   # slow down while turning so the turn wins
                        lw, rw = min(1.0, forward * (1 + steer)), min(1.0, forward * (1 - steer))
                        if not driving:                   # kick to get rolling from a stop
                            d.wheels(lw, rw, speed=1.0)
                            time.sleep(KICK_TIME)
                        d.wheels(lw, rw, speed=FOLLOW_SPEED)
                        driving = True
                        approached = True
                        status = "DRIVE <" if off < -0.15 else "DRIVE >" if off > 0.15 else "DRIVE ^"
            else:
                d.brake()
                was_driving, driving = driving, False
                info = "nobody"
                if (stay is None and approached and not lost_turned and abs(last_off) > LOST_TURN_X
                        and (was_driving or now - last_seen <= LOST_TIMEOUT)):
                    # they slid out of the side of the frame while driving: turn that way now, don't wait
                    lost_turned = True
                    status = "TURN"
                    face_turn(last_off)
                    time.sleep(SEARCH_SETTLE)
                    moved = True
                elif stay is None and approached and now - last_seen > LOST_TIMEOUT:
                    if cm < LOST_NEAR_CM:
                        # camera lost them but the distance sensor says something is right in front: that's them
                        reached = f"lost them on camera, but the distance sensor sees something {cm:.0f} cm ahead - you're right there"
                        break
                    # nothing close ahead: they really moved away -> search again
                    print(f"\n[lost them and nothing is close ahead ({cm:.0f} cm) - searching again]")
                    approached = False
                    looks_left = SEARCH_LOOKS
                    status = "LOOK"
                elif stay in ("arrived", "lost"):
                    status = "STAY"                       # they're right there, probably just too close to see
                elif stay == "edge" and (faced or now - stay_since > EDGE_FIND_TIMEOUT):
                    status = "STAY"                       # already faced them (or gave up looking): wait in place
                elif now - last_seen <= LOST_TIMEOUT:
                    status = "LOST?"
                elif SEARCH and looks_left > 0:
                    # LOOK? = camera glimpse, LOOK~ = distance sensor sees something ahead
                    status = "LOOK?" if raw else "LOOK~" if sonar_sees else "PEEK" if peek else "LOOK"
                    looks_left -= 1                       # stay still and check a few frames first
                elif SEARCH and peek:
                    status = "PEEK"
                    (l, r), looks_left = peek.pop(0)      # quick look to each side before the full search
                    sonar_bonus[0] = False
                    pulse(l, r, PEEK_PULSE)
                    time.sleep(SEARCH_SETTLE if looks_left else 0.25)
                    moved = True
                elif SEARCH:
                    status = "SEARCH"
                    search_step()                         # turns in place - never drives blind
                    moved = True
                    looks_left = SEARCH_LOOKS
                else:
                    status = "WAIT"
            print(f"{status:9s} {info:24s} dist={cm:6.1f} cm   ", end="\r", flush=True)
            if status.startswith("DRIVE"):
                show("driving")
            elif status in ("LOOK", "LOOK?", "LOOK~", "PEEK", "SEARCH", "LOST?", "WAIT"):
                show("searching")
            elif status in ("FACE", "TURN", "CHECK", "STAY", "AT EDGE"):
                show("edge")

        if reached:
            d.stop()
            print(f"\n[{reached}]")
            show("alert")
            alert_until_tap()
            show("happy", hold=3)
            time.sleep(3)
    except KeyboardInterrupt:
        pass
    finally:
        d.close()
        f.close(); b.close(); hc.close()
        cam.close()
        if screen:
            screen.close()
        print(f"\nStopped. Pi power flags: {throttled()} (0x0 = fine)")


# ---------------- display ----------------
def _font(px):
    from PIL import ImageFont
    for path in ("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
                 "/usr/share/fonts/truetype/freefont/FreeSansBold.ttf"):
        if os.path.exists(path):
            return ImageFont.truetype(path, px)
    try:
        return ImageFont.load_default(size=px)
    except TypeError:
        return ImageFont.load_default()


def _fit(img, size):
    """Scale to fit the screen (keep aspect), centered on black."""
    from PIL import Image
    W, H = size
    img = img.convert("RGBA")
    k = min(W / img.width, H / img.height)
    img = img.resize((max(1, int(img.width * k)), max(1, int(img.height * k))), Image.LANCZOS)
    bg = Image.new("RGB", size, (0, 0, 0))
    bg.paste(img, ((W - img.width) // 2, (H - img.height) // 2), img)
    return bg


def load_gif(path, size):
    """[(PIL frame, seconds), ...] for every frame of a GIF."""
    from PIL import Image, ImageSequence
    im = Image.open(path)
    frames = []
    for fr in ImageSequence.Iterator(im):
        dur = fr.info.get("duration") or im.info.get("duration") or 100
        frames.append((_fit(fr, size), max(20, dur) / 1000))
    return frames


def draw_cat_frames(state, size):
    """Fallback cartoon cat drawn with Pillow (used when there's no GIF for a state)."""
    from PIL import Image, ImageDraw
    W, H = size
    r = int(min(W, H) * 0.30)
    fur, inner, line = (235, 170, 90), (250, 160, 170), (40, 30, 30)
    label_font, big_font = _font(max(12, H // 18)), _font(max(16, H // 9))
    spec = {  # eyes, number of frames, seconds per frame, caption
        "sleeping":    ("closed", 6, 0.40, None),
        "greeting":    ("happy",  6, 0.15, "hi!"),
        "idle":        ("open",  12, 0.20, None),
        "focus":       ("narrow", 4, 0.40, None),
        "break":       ("happy",  4, 0.35, "break time"),
        "celebration": ("happy",  6, 0.12, "yay!"),
    }.get(state, ("open", 8, 0.2, None))
    eyes, n, dur, caption = spec
    frames = []
    for i in range(n):
        img = Image.new("RGB", size, (0, 0, 0))
        dr = ImageDraw.Draw(img)
        bob = int(round(r * 0.04 * math.sin(2 * math.pi * i / n)))
        if state == "celebration":
            bob = -int(r * 0.08) if i % 2 else 0
        cx, cy = W // 2, int(H * 0.52) + bob

        # ears
        for sx in (-1, 1):
            ex = cx + sx * int(r * 0.62)
            dr.polygon([(ex - int(r * 0.38), cy - int(r * 0.55)), (ex + sx * int(r * 0.10), cy - int(r * 1.25)),
                        (ex + int(r * 0.38), cy - int(r * 0.55))], fill=fur)
            dr.polygon([(ex - int(r * 0.20), cy - int(r * 0.62)), (ex + sx * int(r * 0.07), cy - int(r * 1.05)),
                        (ex + int(r * 0.20), cy - int(r * 0.62))], fill=inner)
        # head
        dr.ellipse([cx - r, cy - int(r * 0.85), cx + r, cy + int(r * 0.85)], fill=fur)

        # eyes
        blink = state == "idle" and i == n - 2
        look = {0: 0, 1: 0, 2: -1, 3: -1, 4: 0, 5: 0, 6: 1, 7: 1}.get(i % 8, 0) if state == "idle" else 0
        for sx in (-1, 1):
            ex, ey, er = cx + sx * int(r * 0.42), cy - int(r * 0.12), int(r * 0.20)
            w = max(2, r // 18)
            if eyes == "closed" or blink:
                dr.arc([ex - er, ey - er // 2, ex + er, ey + er], 20, 160, fill=line, width=w)
            elif eyes == "happy":
                dr.arc([ex - er, ey - er // 3, ex + er, ey + int(er * 1.4)], 200, 340, fill=line, width=w)
            else:
                dr.ellipse([ex - er, ey - er, ex + er, ey + er], fill=(255, 255, 255))
                pr = int(er * 0.55)
                px, py = ex + look * int(er * 0.35), ey + (int(er * 0.35) if eyes == "narrow" else 0)
                dr.ellipse([px - pr, py - pr, px + pr, py + pr], fill=line)
                dr.ellipse([px - pr // 3 + pr // 3, py - pr // 2, px + pr // 3, py - pr // 6], fill=(255, 255, 255))
                if eyes == "narrow":       # heavy lids = concentrating
                    dr.rectangle([ex - er - 2, ey - er - 2, ex + er + 2, ey - int(er * 0.15)], fill=fur)
                    dr.line([ex - er, ey - int(er * 0.15), ex + er, ey - int(er * 0.15)], fill=line, width=w)

        # nose, mouth, whiskers
        ny = cy + int(r * 0.18)
        dr.polygon([(cx - r // 10, ny), (cx + r // 10, ny), (cx, ny + r // 10)], fill=inner)
        mw = max(2, r // 25)
        dr.arc([cx - r // 5, ny, cx, ny + r // 5], 0, 180, fill=line, width=mw)
        dr.arc([cx, ny, cx + r // 5, ny + r // 5], 0, 180, fill=line, width=mw)
        if state in ("greeting", "celebration"):
            dr.chord([cx - r // 7, ny + r // 8, cx + r // 7, ny + r // 3], 0, 180, fill=(200, 60, 80))
        for sx in (-1, 1):
            for k in (-1, 0, 1):
                x0 = cx + sx * int(r * 0.30)
                dr.line([x0, ny + k * r // 12, x0 + sx * int(r * 0.75), ny + k * r // 7], fill=(255, 240, 220), width=max(1, r // 40))

        # extras
        if state == "sleeping":
            for k in range(3):
                t = ((i + k * 2) % n) / n
                zx, zy = cx + int(r * (0.9 + 0.4 * t)), cy - int(r * (0.6 + 0.9 * t))
                dr.text((zx, zy), "z", fill=(170, 190, 255), font=_font(int(H / 14 * (0.7 + t))))
        if state == "celebration":
            colors = [(255, 90, 90), (90, 200, 255), (255, 220, 80), (140, 255, 140), (220, 120, 255)]
            rnd = random.Random(i)
            for k in range(28):
                x, y = rnd.randrange(W), rnd.randrange(H)
                if abs(x - cx) < r and abs(y - cy) < r:
                    continue
                c = colors[k % len(colors)]
                dr.rectangle([x, y, x + max(3, W // 90), y + max(5, H // 45)], fill=c)
        if state == "focus":
            bx, by = cx - int(r * 0.55), cy + int(r * 0.95)      # little open book
            dr.polygon([(bx, by), (cx, by + r // 8), (cx, by + r // 2), (bx, by + int(r * 0.38))], fill=(230, 230, 240))
            dr.polygon([(cx, by + r // 8), (2 * cx - bx, by), (2 * cx - bx, by + int(r * 0.38)), (cx, by + r // 2)], fill=(210, 210, 225))
        if caption:
            tw = dr.textlength(caption, font=big_font)
            dr.text((cx - tw / 2, max(4, cy - int(r * 1.25) - H // 8)), caption, fill=(255, 255, 255), font=big_font)

        dr.text((8, H - H // 14 - 6), state, fill=(120, 120, 120), font=label_font)
        frames.append((img, dur))
    return frames


def load_sprite_clips():
    """The project's CatMegaFree pixel art: {name: ([PIL frames], fps)}, or None if not found."""
    from PIL import Image
    root = next((d for d in SPRITE_DIRS if os.path.isfile(os.path.join(d, "MochiFree", "Idle.png"))), None)
    if root is None:
        return None

    def strip(path, cell, n, y=0):
        im = Image.open(path).convert("RGBA")
        return [im.crop((i * cell, y, (i + 1) * cell, y + cell)) for i in range(n)]

    clips = {"sit": (strip(os.path.join(root, "MochiFree", "Idle.png"), 32, 10), 8),
             "box": (strip(os.path.join(root, "MochiFree", "Box3.png"), 32, 4), 6)}
    approach = os.path.join(root, "Siamese", "JumpCatttt.png")
    if os.path.isfile(approach):
        clips["approach"] = (strip(approach, 32, 13), 10)
    pochi = os.path.join(root, "PochiFree", "FreeSprites.png")
    if os.path.isfile(pochi):
        clips["eat"] = (strip(pochi, 64, 4, y=0), 5)          # cat eating from a bowl
        clips["startled"] = (strip(pochi, 64, 2, y=64), 4)    # paws up, mouth open
        clips["sleep"] = (strip(pochi, 64, 4, y=128), 3)      # curled up, zZ
    ui = os.path.join(root, "CatUIFree", "free.png")
    if os.path.isfile(ui):
        im = Image.open(ui).convert("RGBA")
        clips["bubble"] = ([im.crop((0, 32, 32, 64))], 1)     # speech bubble with a cat face
        clips["paw"] = ([im.crop((64, 32, 80, 48))], 1)       # paw button
    for want, fallback in (("eat", "box"), ("startled", "sit"), ("sleep", "sit")):
        clips.setdefault(want, clips[fallback])
    clips.setdefault("approach", clips["sit"])
    return clips


class CatScreen(threading.Thread):
    """Shows the cat + a caption on the robot's screen, in its own thread.
    The robot logic just calls show('searching') etc.; drawing never slows down driving."""

    # state: (animation, caption, flash caption?, motion effect, icon)
    STATES = {
        "waking":    ("sleep",    "waking up...",            False, None,   None),
        "searching": ("sit",      "looking for you...",      False, "look", None),
        "found":     ("sit",      "there you are!",          False, None,   "bubble"),
        "driving":   ("approach", "on my way!",              False, None,   None),
        "edge":      ("startled", "whoa, edge!",             False, "shake", None),
        "alert":     ("box",      "tap me twice!",           True,  None,   "paw"),
        "happy":     ("eat",      "yay! focus time is over", False, None,   None),
        "sleeping":  ("sleep",    "",                        False, None,   None),
    }

    def __init__(self):
        super().__init__(daemon=True, name="cat-screen")
        self.state = "waking"
        self.hold_until = 0.0
        self.ready = threading.Event()
        self.failed = None
        self.stop_event = threading.Event()

    def show(self, state, hold=0.0):
        """Switch to a state. hold>0 keeps it on screen at least that long (e.g. 'found')."""
        now = time.time()
        if now < self.hold_until and hold == 0:
            return
        self.state = state
        self.hold_until = now + hold

    def close(self):
        self.stop_event.set()
        self.join(timeout=2)

    def run(self):
        try:
            os.environ.setdefault("SDL_FRAMEBUFFER_ACCELERATION", "0")   # Pi fullscreen 'locked surface' fix
            pygame, screen = _open_screen()
            pygame.mouse.set_visible(False)
            pygame.font.init()
            W, H = screen.get_size()
            to_surf = getattr(pygame.image, "frombytes", None) or pygame.image.fromstring
            clips = load_sprite_clips()
            frames = {}
            if clips:
                for name, (imgs, fps) in clips.items():
                    # icons small; 64px sheets have more empty border, so scale them up to match the 32px cat
                    target = 0.2 if name in ("bubble", "paw") else 0.7 if imgs[0].height >= 64 else 0.55
                    k = max(1, int(H * target / imgs[0].height))         # crisp integer pixel scaling
                    frames[name] = ([pygame.transform.scale(to_surf(im.tobytes(), im.size, "RGBA").convert_alpha(),
                                                            (im.width * k, im.height * k)) for im in imgs], fps)
            else:                                                          # no sprites: drawn cat
                for st in ("idle", "greeting", "sleeping", "celebration"):
                    drawn = draw_cat_frames(st, (int(W * 0.6), int(H * 0.7)))
                    frames[st] = ([to_surf(im.tobytes(), im.size, "RGB").convert() for im, _ in drawn], 5)
                for want, have in (("approach", "idle"), ("sit", "idle"), ("box", "greeting"), ("eat", "celebration"),
                                   ("startled", "greeting"), ("sleep", "sleeping")):
                    frames[want] = frames[have]
            font = pygame.font.Font(None, max(28, H // 10))
            captions = {st: font.render(spec[1], True, (255, 255, 255)) for st, spec in self.STATES.items() if spec[1]}
            clock = pygame.time.Clock()
            self.ready.set()
            t0 = time.time()
            while not self.stop_event.is_set():
                for _ in pygame.event.get():
                    pass                                                   # keep the window responsive
                clip, _, flash, effect, icon = self.STATES.get(self.state, self.STATES["searching"])
                imgs, fps = frames[clip]
                t = time.time() - t0
                img = imgs[int(t * fps) % len(imgs)]
                cx, cy = W // 2, int(H * 0.58)
                if effect == "look" and int(t / 1.2) % 2:                 # turn head side to side
                    img = pygame.transform.flip(img, True, False)
                elif effect == "hop":
                    cy -= int(abs(math.sin(t * 6)) * H * 0.06)
                elif effect == "shake":
                    cx += int(math.sin(t * 40) * W * 0.008)
                screen.fill((0, 0, 0))
                rect = img.get_rect(center=(cx, cy))
                screen.blit(img, rect)
                if icon in frames:
                    ic = frames[icon][0][0]
                    if icon == "paw":                                      # pulsing tap button
                        z = 1 + 0.15 * math.sin(t * 6)
                        ic = pygame.transform.scale(ic, (int(ic.get_width() * z), int(ic.get_height() * z)))
                        screen.blit(ic, ic.get_rect(center=(rect.right + ic.get_width(), rect.centery)))
                    else:                                                  # speech bubble by the head
                        screen.blit(ic, ic.get_rect(bottomleft=(rect.right - rect.width // 6, rect.top + rect.height // 4)))
                cap = captions.get(self.state)
                if cap and (not flash or int(t * 2) % 2 == 0):
                    screen.blit(cap, cap.get_rect(center=(W // 2, int(H * 0.12))))
                if DISPLAY_MIRROR or DISPLAY_FLIP:
                    flipped = pygame.transform.flip(screen.copy(), DISPLAY_MIRROR, DISPLAY_FLIP)
                    screen.blit(flipped, (0, 0))
                pygame.display.flip()
                clock.tick(15)                                             # pixel art: 15 fps is plenty
            pygame.quit()
        except Exception as e:
            self.failed = e
            self.ready.set()


def start_cat_screen():
    """Start the cat screen; returns it, or None if the display can't open (robot keeps working)."""
    if not SHOW_CAT_IN_FOLLOW:
        return None
    cs = CatScreen()
    cs.start()
    cs.ready.wait(timeout=10)
    if cs.failed or not cs.ready.is_set():
        print(f"[screen] cat display unavailable ({cs.failed or 'timed out'}) - continuing without it")
        return None
    return cs


def load_animations(size):
    """{name: [(PIL frame, seconds), ...]} - GIFs from GIF_DIR, drawn cat for any missing state."""
    anims, used = {}, set()
    gifs = sorted(fn for fn in os.listdir(GIF_DIR) if fn.lower().endswith(".gif")) if os.path.isdir(GIF_DIR) else []
    for state in DISPLAY_STATES:
        match = next((fn for fn in gifs if state in fn.lower() and fn not in used), None)
        if match:
            anims[state] = load_gif(os.path.join(GIF_DIR, match), size)
            used.add(match)
            print(f"  {state:12s} <- cat_gifs/{match} ({len(anims[state])} frames)")
    for fn in gifs:                                  # GIFs that aren't named after a state still get shown
        if fn not in used:
            name = os.path.splitext(fn)[0]
            anims[name] = load_gif(os.path.join(GIF_DIR, fn), size)
            print(f"  {name:12s} <- cat_gifs/{fn} ({len(anims[name])} frames)")
    for state in DISPLAY_STATES:
        if state not in anims:
            anims[state] = draw_cat_frames(state, size)
            print(f"  {state:12s} <- drawn cat (no GIF named '*{state}*.gif')")
    if DISPLAY_MIRROR or DISPLAY_FLIP:
        from PIL import ImageOps
        for name, frames in anims.items():
            out = []
            for img, d in frames:
                if DISPLAY_MIRROR:
                    img = ImageOps.mirror(img)
                if DISPLAY_FLIP:
                    img = img.rotate(180)
                out.append((img, d))
            anims[name] = out
    return anims


def _open_screen():
    import pygame
    if "DISPLAY" not in os.environ and "WAYLAND_DISPLAY" not in os.environ and os.path.exists("/tmp/.X11-unix/X0"):
        os.environ["DISPLAY"] = ":0"            # running over SSH: use the Pi's own screen
    for driver in (None, "kmsdrm"):
        if driver:
            os.environ["SDL_VIDEODRIVER"] = driver
        try:
            pygame.display.init()
            screen = pygame.display.set_mode((0, 0), pygame.FULLSCREEN)
            return pygame, screen
        except pygame.error as e:
            print(f"[display] {'default' if not driver else driver} video failed: {e}")
            pygame.display.quit()
    pygame.display.init()
    return pygame, pygame.display.set_mode(DISPLAY_WINDOW)


def run_display():
    only = sys.argv[2] if len(sys.argv) > 2 else None
    print("DISPLAY TEST. Keys (if a keyboard is plugged in): SPACE/RIGHT next, LEFT back, 1-9 pick,")
    print(f"  A auto-cycle on/off, Q/ESC quit. Auto-cycles every {DISPLAY_CYCLE} s. Ctrl+C in the terminal also quits.")
    pygame, screen = _open_screen()
    pygame.mouse.set_visible(False)
    size = screen.get_size()
    print(f"[display] {size[0]}x{size[1]}, loading animations:")
    anims = load_animations(size)
    to_surf = getattr(pygame.image, "frombytes", None) or pygame.image.fromstring
    surfs = {n: [(to_surf(img.tobytes(), img.size, "RGB").convert(), d) for img, d in fr] for n, fr in anims.items()}
    names = list(surfs)
    idx = names.index(only) if only in names else 0
    if only and only not in names:
        print(f"[display] no animation called '{only}'. Options: {', '.join(names)}")
    auto = only is None
    clock = pygame.time.Clock()
    frame, frame_t, state_t = 0, time.time(), time.time()
    shown = None
    try:
        while True:
            for ev in pygame.event.get():
                if ev.type == pygame.QUIT:
                    return
                if ev.type == pygame.KEYDOWN:
                    if ev.key in (pygame.K_q, pygame.K_ESCAPE):
                        return
                    if ev.key in (pygame.K_SPACE, pygame.K_RIGHT):
                        idx = (idx + 1) % len(names)
                    elif ev.key == pygame.K_LEFT:
                        idx = (idx - 1) % len(names)
                    elif pygame.K_1 <= ev.key <= pygame.K_9 and ev.key - pygame.K_1 < len(names):
                        idx = ev.key - pygame.K_1
                    elif ev.key == pygame.K_a:
                        auto = not auto
                        print(f"\n[display] auto-cycle {'on' if auto else 'off'}")
                    state_t = time.time()
            now = time.time()
            if auto and now - state_t > DISPLAY_CYCLE:
                idx = (idx + 1) % len(names)
                state_t = now
            name = names[idx]
            if name != shown:
                frame, frame_t, shown = 0, now, name
                print(f"[display] {name}")
                screen.blit(surfs[name][0][0], (0, 0))
                pygame.display.flip()
            seq = surfs[name]
            if now - frame_t >= seq[frame][1]:           # only redraw when the frame changes (low CPU)
                frame = (frame + 1) % len(seq)
                frame_t = now
                screen.blit(seq[frame][0], (0, 0))
                pygame.display.flip()
            clock.tick(30)
    except KeyboardInterrupt:
        pass
    finally:
        pygame.quit()


def run_catscreen():
    print("CAT SCREEN TEST: shows every robot state for 3 s each (Ctrl+C to stop).")
    cs = start_cat_screen() if SHOW_CAT_IN_FOLLOW else None
    if cs is None:
        cs = CatScreen()
        cs.start()
        cs.ready.wait(10)
        if cs.failed:
            print(f"[screen] failed: {cs.failed}")
            return
    try:
        for st in CatScreen.STATES:
            print(f"  {st}")
            cs.show(st)
            time.sleep(3)
    except KeyboardInterrupt:
        pass
    finally:
        cs.close()


def run_audio():
    out = sounds.AUDIO_OUT if sounds and sounds.AUDIO_OUT else None
    dev = ["-D", out] if out else []
    print(f"Speaker ({out or 'default'}): you should hear 'front left' then 'front right' "
          "(your speaker is on the right output).")
    subprocess.run(["speaker-test", *dev, "-t", "wav", "-c", "2", "-l", "1"])
    if sounds:
        print("Cat check: meow")
        sounds.play("meow", wait=True)


def run_camera():
    for cmd in ("rpicam-still", "libcamera-still"):
        try:
            subprocess.run([cmd, "-o", "/tmp/camera_test.jpg", "-t", "2000"], check=True)
            print("Saved /tmp/camera_test.jpg")
            return
        except FileNotFoundError:
            continue
    print("rpicam-still / libcamera-still not found")


def run_sounds():
    if sounds is None:
        print("deskbuddy/cat_sounds.py not found - put it in the same folder as this file")
        return
    print("Rendering sounds (first time takes a few seconds)...")
    sounds.preload()
    for name in sounds.SOUNDS:
        print(f"  {name}")
        sounds.play(name, wait=True)
        time.sleep(0.4)


MODES = {"check": run_check, "watch": run_watch, "motors": run_motors,
         "drive": run_drive, "imu": run_imu, "audio": run_audio, "camera": run_camera, "sounds": run_sounds,
         "tap": run_tap, "detect": run_detect, "follow": run_follow,
         "steer": run_steer, "straight": run_straight, "display": run_display,
         "catscreen": run_catscreen}

if __name__ == "__main__":
    mode = sys.argv[1] if len(sys.argv) > 1 else ""
    if mode in MODES:
        MODES[mode]()
    else:
        print(__doc__)
