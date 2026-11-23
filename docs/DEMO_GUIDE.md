# Software demonstration before assembly

## Launch the robot app

```sh
.venv/bin/python web_app.py --demo
```

Open http://localhost:8000. This is explicitly simulated hardware: 20-second focus,
5-second break, 3-second attention grace, and temporary in-memory session data.
No GPIO or real camera is accessed. The demo cannot be combined with hardware mode.

For the companion window and tones in the **same process**:

```sh
.venv/bin/python web_app.py --demo --display --sound
```

Do not start `main.py` alongside it on a physical robot. The single web controller
owns all outputs and renders the display from the same companion state. Display
keys: F starts/pauses/resumes, X requests safety reset, Space emergency-stops, T
reacts, Q/Escape quits. Display closing, signal shutdown and controller errors stop
outputs. GPIO/driver failures are still handled by the independent safety worker.

## Show a coherent sequence

1. Explain that wheels/camera/sensors are mock adapters; show the Simulation label.
2. Inspect healthy readings and press Reset safety latch. Reset is always explicit.
3. Hold Forward, release outside the button, and show both wheels return to zero.
4. Choose Person to left/right, then Face me. Show opposite signed wheel outputs.
   Center the mock person; the turn stops. It also stops at its time limit.
5. Start focus: the robot parks. In the simulator choose Look away, keeping the
   person off-center. After the grace period show a nudge and a bounded facing turn.
6. Introduce an IR obstacle while a motion is requested. Outputs latch off. Clear
   the obstacle: they remain inhibited until a new healthy reset.
7. Repeat with a cliff signal. There is no automatic escape maneuver.
8. Inject a camera fault during focus. Attention becomes unknown and motion stops.
9. Let focus finish. Show one saved session, break advice, then celebration/idle.
10. Start/pause a session in normal mode, restart the process, and show paused
    recovery. Demo mode uses temporary data, so use normal mode for this step.

A mock target moved to center is an injected observation, not a simulated physical
wheel/desk model. Do not describe measured angles or successful desk navigation.

## Automated evidence

```sh
.venv/bin/python scripts/demo_robot.py
```

This runs a short integrated scenario without a web port or real hardware, checks
fault/reset paths and session recovery, and writes:

- `data/validation/robot-demo.json`: results and motor/state trace.

```sh
node scripts/check_robot_ui.mjs
```

The optional browser check expects an idle simulated server on port 8000, Node 22+
and Google Chrome. It checks actual pointer and keyboard driving, release, timer,
coaching controls and responsive layout. It leaves the robot emergency-stopped.

## Test the real camera before soldering

Install only vision dependencies, then run real vision with mock motors/sensors:

```sh
.venv/bin/python -m pip install -r requirements-vision.txt
.venv/bin/python web_app.py --live-camera
```

This opens the configured camera (default USB index 0); your operating system may
ask for camera permission. No frames are recorded. The page shows Live camera but
still identifies simulated wheels/sensors. Camera injection controls are disabled.
Use seated-user observations to tune placement and grace period. Face visibility
is an attention cue, never proof of concentration. Close the app to release capture.

## Prepare the actual hardware later

```sh
.venv/bin/python scripts/check_setup.py --hardware --config config.local.json --display --sound
```

Preflight checks files, configuration and packages without opening GPIO or the
camera. Missing assignments are errors; it cannot verify wiring/commissioning.
Once the parts and wiring have been confirmed, the integrated hardware command is:

```sh
.venv/bin/python web_app.py --hardware --config config.local.json --display --sound
```

Autonomous facing starts off unless enabled with `--autonomy` or the app. It is
not persisted across restarts. Following/forward translation is separately and
explicitly operator-enabled. Every restart begins with motors inhibited.
