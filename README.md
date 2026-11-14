# Mobile Holographic Desk Companion

Python controller for a CSCE 462 Raspberry Pi 3B+ desktop robot. Simulation is the
default. It includes motor planning, independent safety monitoring, threaded vision
and range sensing, six companion states, study timers, procedural Pygame art and
short generated sounds. The original `pepper_ghost.py` and `index.html` display
prototypes are preserved; the integrated renderer adapts their character design.

**No physical hardware has been tested.** GPIO pins and driver/sensor models remain
unassigned. Hardware mode refuses to initialize until configuration is supplied.

## Run on a development computer

Python 3.10 or newer is required. Headless simulation and core tests need no packages:

```sh
python3 main.py --mock --headless --demo --duration 11
python3 -m unittest discover -s tests -v
```

The scripted demo starts inhibited, resets after healthy readings, tracks a mock
person, changes proximity, triggers an edge stop, simulates manual repositioning
and reset, then completes a two-second focus session and a short break. The initial
sleeping state wakes immediately because the simulated person starts visible.
The demo never accesses physical outputs. Without `--demo`, all modes require an
operator reset (`X`) before movement. Headless runs have no keyboard controls;
use `--duration`, Ctrl+C, or SIGTERM to exit.

For a window, animations, audio and keyboard interaction:

```sh
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python main.py --mock
python main.py --mock --demo --duration 11
```

Use `--fullscreen` for the HDMI screen, `--mute` to disable sound, `--debug` for
motor/range/vision readings and cliff changes, and `--config config.local.json`
for JSON overrides. Defaults and configuration validation are in `config.py`.
Startup and every latched fault require healthy readings for `safe_settle`
(default 0.5 seconds) followed by `X`. Clearing the mock edge alone does not resume.

| Key | Action |
| --- | --- |
| Esc / Q | Clean shutdown |
| Space | Latched emergency stop |
| X | Inspect the surface, then request safety reset |
| A | Toggle automatic following; initially enabled |
| Arrow keys | Mock-only movement pulse for 0.25 s; disables automatic following |
| P | Mock person visible/hidden |
| J / K / L | Mock person at left/center/right; freezes automatic horizontal motion |
| 7 / 8 / 9 | Mock distance: 0.30 / 0.57 / 0.95 metres |
| E | Toggle mock front-left edge |
| I | Toggle mock range/cliff failure |
| V | Toggle mock camera failure |
| T | Tap reaction (sound, surprised expression, wake from sleep) |
| F | Start focus session |
| 1 / 2 / 3 / 4 / 5 / 6 | Sleeping / Greeting / Idle / Focus / Break / Celebration |
| M / R | Toggle horizontal mirror / 180-degree display rotation |

Keyboard commands are processed only while the Pygame window has focus. Arrow
pulses expire rather than persisting after a lost key release. `A` re-enables
following. Movement and sensor injection keys are ignored in hardware mode.
Behavior controls do not bypass safety. `offset_x`, `offset_y`, `mirror`,
`rotate_180`, `width`, and `height` adjust the reflected image; the unused pixels
remain black. `assets/README.md` describes sprite and WAV replacement points.

## Architecture and behavior

| File | Responsibility |
| --- | --- |
| `main.py` | Startup, event/control loop, command dispatch, shutdown |
| `config.py` | Hardware choices, thresholds, speeds and validation |
| `camera.py` | Camera adapters, HOG detection, horizontal smoothing, latest observation |
| `sensors.py` | Mock sensors, digital GPIO inputs, optional ToF adapters, range worker |
| `safety.py` | Independent cliff sampling, freshness checks, latch/reset and command watchdog |
| `motors.py` | Pure movement planner, slew limiting, motor lock and output adapters |
| `behaviors.py` | Six-state finite-state machine, tap reactions and sound events |
| `timer.py` | Nonblocking monotonic countdown |
| `display.py` | Replaceable character renderer and HDMI output |
| `audio.py` | Nonblocking generated tones or optional WAVs |

The Pygame/control loop runs at up to 30 Hz, the range worker at up to 20 Hz, vision
at up to 4 Hz, and safety polls digital cliff inputs at a target 100 Hz. Vision
keeps one observation instead of queuing frames; OpenCV uses one CPU thread and
320×240 frames by default. No neural networks, downloads, accounts or cloud calls
are used at runtime. Measure actual rates on your Pi and tune from evidence.

Sleeping → Greeting on person arrival or a tap; Greeting → Idle after two seconds.
Idle → Sleeping after inactivity without a person. `F` starts Focus; expiry records
a completed session and enters Break, with a notification. Break expiry or a tap
enters Celebration; after three seconds it returns to Idle. Focus and break timers
continue even if the person leaves. Tap during focus reacts without resetting the
timer. Sessions are counted in memory only; restarts do not preserve a timer.
Automatic movement operates in Greeting and Idle, and stops during study, break,
sleep, and celebration. Mock manual pulses can demonstrate movement in any state.

## Person tracking and movement limitations

Hardware vision uses OpenCV's built-in HOG descriptor with its pretrained linear
SVM full-body people detector. This is a practical CPU-only baseline requiring no
custom training. It chooses the largest detected body and smooths its normalized
horizontal center with an exponential moving average (`smoothing=0.4`). No detection
means an immediate stop intention; it does not coast on the previous location.

HOG often misses a seated person whose upper body or face is all the desk camera
sees. It also has false positives, poor low-light/occlusion performance, and no
identity tracking; the chosen target can change when several people appear.
Small frames reduce CPU cost but miss distant bodies. This is **not reliable
seated-user recognition**. Test camera placement before enabling following; a
future face or fiducial adapter can replace vision without changing motor safety.
USB backends may buffer frames despite the buffer-size request; timestamps measure
acquisition/detection work, not guaranteed exposure time.

Defaults: normalized horizontal error outside ±0.18 causes a turn in place;
otherwise distance above 0.70 m commands forward, and 0.45–0.70 m commands stop.
Below 0.45 m commands reverse only with rear coverage verified; otherwise stop.
Distance takes priority when too close. Speeds are normalized PWM duty fractions,
not metres per second; wheel orientation and braking distance need calibration.
Speed changes are limited, direction reversals first drop to zero, and stop
commands immediately request zero output without a deceleration ramp.

The single forward ToF reading belongs to the nearest object in its cone, which
may be unrelated to the detected person. It is not depth from the camera. Invalid,
nonfinite, out-of-calibrated-range or stale readings inhibit motion. Do not smooth
away close obstacles. A very distant/no-return reading stops the robot.

References for implemented APIs:
[OpenCV HOG](https://docs.opencv.org/4.11.0/d5/d33/structcv_1_1HOGDescriptor.html),
[GPIO Zero outputs](https://gpiozero.readthedocs.io/en/stable/api_output.html),
[GPIO Zero inputs](https://gpiozero.readthedocs.io/en/stable/api_input.html),
[Picamera2 manual](https://datasheets.raspberrypi.com/camera/picamera2-manual.pdf), and
[Adafruit VL53L0X source/API](https://docs.circuitpython.org/projects/vl53l0x/en/latest/_modules/adafruit_vl53l0x.html).

## Safety contract and physical integration

A detected edge, invalid cliff input, range/camera fault, stale critical reading,
or control timeout immediately requests zero motor output and inhibits new
commands under the same output lock. All motion is blocked after an edge; there
is no automatic escape maneuver. Reposition the robot by hand, resolve the cause,
wait for stable healthy readings, then press `X`. A failed reset keeps the latch
closed. An empty cliff sensor set is a fault. A blocked range or camera driver
cannot block cliff polling; stale observations trip the monitor. The main loop
also inhibits motors if the safety worker misses its heartbeat. SIGINT, SIGTERM,
startup failures and exceptions attempt motor stop before other cleanup.

Linux/Python GPIO is not a hard real-time or certified fall-prevention system.
The 100 Hz setting is a target, not a guaranteed stop latency. Zero output may
coast depending on the driver. Software cannot stop a wedged kernel, loss of CPU
scheduling, SIGKILL, power faults or an electrically stuck motor driver. Binary
GPIO sensors cannot distinguish every stuck-safe/disconnected failure from a
valid surface; select electrical bias/polarity and a diagnostic interface that
fails safely. Use a hardware motor-enable interlock/watchdog for unattended
movement, and physically restrain the robot during commissioning. Sensor offset,
speed and braking distance must leave room to stop before wheels reach an edge.

Before physical integration provide and verify:

1. Motor driver model, input truth table, PWM support, enable/standby requirements,
   logic voltage, motor supply, common ground, and wheel direction. The included
   `gpiozero_two_input` adapter is only for a confirmed forward/backward two-input
   interface. EN/STBY and extra driver pins are not managed by this adapter;
   choose a different adapter when needed. GPIO numbers use BCM numbering.
2. Actual motor pin pairs and each cliff sensor pin in `cliff_pins`. Configure
   `cliff_pull_up` and `cliff_active_state` from the tested electrical behavior.
   The latter says whether GPIO Zero's logical `is_active` means an edge; with
   `pull_up=true`, GPIO Zero's active signal is LOW. Do not confuse this with raw
   HIGH. All cliff sensors currently share polarity/pull settings; adapt
   `HardwareSensors` if models differ or use analog/I2C interfaces.
3. Cliff placement covering the **entire swept wheel footprint**, including both
   corners, rear, and in-place turns. Set `footprint_verified=true` only after
   validating coverage and stopping margins. `rear_verified=true` independently
   allows reverse; leave false to prohibit all automatic reverse movement.
4. ToF model and calibrated range. Select `tof_backend="vl53l0x"` only for a
   confirmed Adafruit-compatible VL53L0X breakout; install its library and Blinka,
   enable I2C, and confirm `tof_address`. This adapter converts `.range` from mm
   to metres and sets a read timeout. It does not expose all sensor quality flags;
   in-range but poor-quality returns may require a more diagnostic adapter.
5. For a different ToF, set `tof_backend="plugin"` and
   `tof_factory="your_module:create_range"`. The factory receives Config and
   returns an object with `read_m()` (finite metres, `None` or raise on failure)
   and `close()`. Implement model-specific timeout/status validation there.
   Range calls must have bounded driver timeouts; stale checks are an additional
   guard. Do not access GPIO or motor outputs from this plugin.
6. Camera type: `camera_backend="usb"` and `camera_index`, or `"picamera2"`.
   Test `camera_flip` against actual left/right target motion independently of
   display mirroring. Picamera2 uses `RGB888`, whose byte layout is BGR for OpenCV.
7. Optional tap pin and polarity, digital output voltage/debounce requirements,
   HDMI mode/reflector orientation, and audio output device. Tap input is optional
   and is not a safety sensor. Pins must be 3.3 V compatible; do not connect motor
   power or 5 V signals directly to Pi inputs.

Copy `config.example.json` to ignored `config.local.json` and enter measured values.
The example intentionally cannot run hardware. Do the first tests with wheels
lifted and outputs restrained; verify every edge sensor, fault/reset path, motor
direction and stop margin before a supervised desk test. No configuration file
in this repository contains guessed GPIO assignments.

## Raspberry Pi setup

Use Raspberry Pi OS with Python 3.10+ (for example Bookworm), a desktop for initial
HDMI/Pygame testing, and enable I2C if the chosen sensor requires it. Prefer OS
packages for platform libraries and the camera stack to avoid compiling OpenCV on
Pi 3. These commands install software; this project does not run them automatically:

```sh
sudo apt update
sudo apt install python3-venv python3-pygame python3-opencv python3-gpiozero
# Only if a Raspberry Pi Camera Module is selected:
sudo apt install python3-picamera2
python3 -m venv --system-site-packages .venv
source .venv/bin/activate
python main.py --mock --fullscreen
```

`requirements-hardware.txt` provides pip alternatives for GPIO Zero/OpenCV when
OS packages are unsuitable; avoid installing both OpenCV distributions into the
same environment. Only after confirming VL53L0X hardware:

```sh
python -m pip install adafruit-blinka adafruit-circuitpython-vl53l0x
```

Grant the actual service user the OS-specific GPIO/I2C/video/audio access needed.
Do not run the application as root to work around a permissions issue. Once
configured and restrained, run:

```sh
python main.py --hardware --config config.local.json --fullscreen --debug
```

Hardware starts inhibited until `X`. In headless hardware mode no keyboard reset
is available, so motors remain inhibited; add an appropriately wired operator
reset interface before considering unattended headless deployment.

## Boot startup with systemd

`systemd/desk-companion.service` is an installable **template**, defaulting to mock.
Replace every `USER` and path with the actual non-root account and checkout.
The X11 `DISPLAY`/`XAUTHORITY` example requires an existing desktop session. With
Wayland, configure the real session's `XDG_RUNTIME_DIR`, `WAYLAND_DISPLAY`, and SDL
backend instead; `After=graphical.target` alone does not authenticate a display.
Configure desktop autologin if the chosen setup needs a session at boot. Verify
manual Pygame operation in that environment first. No service has been installed
or enabled by this work.

After editing the template locally:

```sh
sudo cp systemd/desk-companion.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now desk-companion.service
journalctl -u desk-companion.service -f
sudo systemctl stop desk-companion.service
```

After supervised hardware commissioning, change `ExecStart` to use `--hardware
--config /home/USER/CSCE462_Project/config.local.json --fullscreen` instead of
`--mock`. A restart always requires another operator reset. The service limits
restart loops and sends SIGTERM for clean shutdown. Adjust paths in this example
to match the actual installation.

## Validation

`python3 -m unittest discover -s tests -v` covers movement decisions, reverse
permission, lost/stale targets, malformed range data, speed ramps, immediate stop,
watchdogs, latched overrides/reset settling, GPIO exceptions, all state/timer
transitions, a blocked range worker, a running safety thread while control stalls,
CLI startup and unconfigured hardware refusal. Tests use standard-library mocks,
not GPIO. The full scripted simulation was also run headlessly and with SDL dummy
video/audio. All six states were rendered with Pygame and the four generated
sounds were exercised through a dummy audio driver. This verifies software paths,
not physical display geometry, audible sound, tracking accuracy or real stop times.

For a display-free SDL smoke run when Pygame is installed:

```sh
SDL_VIDEODRIVER=dummy SDL_AUDIODRIVER=dummy python3 main.py --mock --demo --duration 11
```
