# Deskbuddy

> **New here?** Follow [docs/SETUP_STEPS.md](docs/SETUP_STEPS.md) (simulation → camera → full robot).
> How the integrated robot works: [docs/DESKBUDDY.md](docs/DESKBUDDY.md).

Python controller for a CSCE 462 Raspberry Pi 3B+ desktop robot. Simulation is the
default. It includes motor planning, independent safety monitoring, threaded vision
and range sensing, six companion states, study timers, a pixel-art cat loaded from
the original CatMegaFree PNG sheets, and short generated sounds. Blender is not required.
The original procedural character remains available as a fallback in `display.py`.

**No physical hardware has been tested.** GPIO pins and driver/sensor models remain
unassigned in the generic example. The supplied L298N/HC-SR04/Camera Module 3
parts list now has a [dedicated wiring and test guide](docs/HARDWARE.md) and
`config.pi3b-l298n.example.json`. That profile preserves both front sensors on
GPIO26 and both rear sensors on GPIO21 as two grouped inputs. Shared-line behavior
and electrical checks remain unverified, so it deliberately cannot arm hardware.
Hardware mode refuses to initialize until configuration is supplied.

## Holographic cat animations

```sh
.venv/bin/python sprite_demo.py
```

This separate window shows a larger pixel cat on black, with only an active focus
countdown and brief XP/level-up text when relevant. Normal and focus modes use
natural idle/sitting/occasional box variations; completions trigger a short box-peek
celebration. Nighttime/inactivity selects the inspected sleeping frames. There are
no work props, feeding mechanics or productivity controls on the pet display.
See [sprite source regions, behavior and testing](docs/SPRITES.md).

## Software handoff

See [CSCE 462 requirement coverage](docs/REQUIREMENTS.md) for the requested
features, their implementations, reproducible checks, and physical testing limits.

The robot software now includes bounded autonomous facing, a combined app/display
process, camera-only development mode, paused timer recovery, and an automated
simulation demo. See [software readiness](docs/SOFTWARE_STATUS.md) for what is
implemented versus still dependent on the physical parts, and the
[demonstration guide](docs/DEMO_GUIDE.md) for a presentation sequence.

```sh
.venv/bin/python web_app.py --demo --display --sound
.venv/bin/python scripts/demo_robot.py
```

The second command writes a reproducible software-only report under
`data/validation/`. The software results are not a claim of 80% physical completion.

## Web control panel

The web app uses a pixel-style interface matching the cat assets. **Focus**
contains tasks and focus sessions; **Robot** contains movement and sensors;
**Settings** contains sound, presence reminders and automatic facing.
Task names/projects can be edited. Start the separate cat display with `--display`.
The screen is mounted vertically facing the user directly; no reflector is used.
Tasks, sessions and preferences are stored in a local SQLite database on the
controller. No pet animation or camera preview appears in the browser.
See [web app guide](docs/WEB_APP.md).

## Robot control app

This is a **mobile productivity helper robot**. Its app is the control panel for
its camera, wheels, IR/cliff sensors, Pomodoro timing, and companion behaviors.
See [PROJECT_PURPOSE.md](PROJECT_PURPOSE.md) for the product direction. Tasks and
statistics are secondary, optional session notes.

```sh
python3 web_app.py
```

Open **http://localhost:8000**. No extra web dependencies are needed. The app starts
in simulation with the wheels inhibited and following off. The Robot view contains
person detection status, a fixed-speed hold-to-drive pad, signed wheel PWM telemetry,
individual cliff/IR readings, safety reset, and emergency stop.

### Drive from the app

Select the **Robot** tab. After inspecting the surface and waiting for healthy readings, press **Reset safety**. Hold a direction button or an arrow key (outside text fields) to move;
release it to stop. **Space** (outside focused controls) triggers the emergency stop.
The center stop button stops driving without latching a fault. Changing tabs,
losing window focus, releasing touch, or leaving the page sends a stop. Manual
commands expire after 0.3 seconds without renewal, even if the browser disconnects.
Sequence numbers reject delayed drive packets older than a released command. Stop/reset and mode changes revoke the drive authorization epoch; queued commands from before a reset cannot restart motion. An active driver owns the lease until release/expiry.

Manual driving works in **both simulation and configured hardware mode** through
`Application.drive()` and the existing motor/safety controller. It disables
following. Forward movement and turns are refused near an obstacle, and hardware
reverse requires verified rear coverage. IR obstacles, cliffs, invalid/stale safety
readings, camera failure, and watchdog faults stop and latch the outputs. Clear
the cause, inspect the robot, then explicitly reset; no automatic escape maneuver.
Automatic following is available while greeting/idle. Starting focus parks the
robot and disables following; manual driving remains available during a session.

### Attention check-ins and robot behaviors

During an unpaused focus session, OpenCV's frontal-face cascade supplies a **face
visibility cue**. A face or HOG body detection also supplies the tracking target.
After 15 seconds continuously out of view the robot gives a gentle check-in, with
at least 60 seconds between reminders. The grace period and cooldown are configured
with `attention_grace_seconds` and `attention_nudge_seconds`. Camera faults or stale
frames produce **unknown**, rather than labeling the user distracted. Breaks and
paused sessions suppress check-ins. The app can turn check-ins off or snooze them
for five minutes. The Pomodoro keeps running when the user leaves; the robot does
not silently pause or penalize time.

Face visibility does **not** establish attention, gaze, identity, or concentration.
Reading, looking down, lighting, and camera angle can all hide a focused user's
face. Test the camera position with a seated user. Frames are processed locally;
Camera frames remain internal to vision processing; the web app does not expose a camera preview.
The OpenCV Python wheel normally includes the frontal-face cascade; OS packages
may need a system cascade path supplied as `face_cascade_path` in the JSON config.

The robot greets arrivals, responds to taps or **Say hello**, rests, celebrates,
and signals Pomodoro transitions. Break reminders suggest stretching/resting eyes;
optional water reminders run every 45 minutes during focus. The activity feed shows
greetings, check-ins, reactions, and reminders. Enable browser chimes in the panel,
or run `python3 web_app.py --sound` to play tones on the robot's audio output
(requires Pygame). When autonomous facing is enabled, arrival, attention check-ins, and breaks can trigger a camera-guided turn, bounded to 0.6 seconds by default. Centered/lost targets or unsafe readings stop the turn. Manual control cancels it. There is no automatic desk roaming; angles/distances require physical calibration.

The simulation panel lets you look away, leave/return, introduce an IR obstacle or
cliff, change range, and inject faults. These are mock signals, not camera analysis
of the development computer. Hardware mode reports detection status without displaying camera images.

### Persistence and Raspberry Pi operation

Pomodoro durations, optional session intentions, completed sessions, check-in
preferences, and the water-reminder preference persist in
`data/productivity.sqlite3` (ignored by Git). Active timers and selected intentions are checkpointed once per second and recover **paused** after restart; downtime is not counted. Snoozes, nudge counters, autonomy enablement, and robot activity reset. Timers
continue while the browser is closed, as long as the Python controller is running.
Completed focus sessions automatically start a break. Reset discards an unfinished
session. Duration changes apply to the next session.

Use `--database PATH` for another SQLite file and `--port 8001` to change the port.
Run only one controller against the robot: `web_app.py` and `main.py` own the same
hardware and must not run together on a physical robot.

After verifying the hardware configuration described below:

```sh
python3 web_app.py --hardware --config config.local.json --sound
```

Digital IR obstacle sensors use the `ir_pins` name-to-BCM-pin mapping plus
`ir_pull_up` / `ir_active_state`. Logical active means obstacle, independently of
cliff polarity. Every configured IR sensor is sampled by the safety worker; an
obstacle or invalid reading latches all wheel movement off. With no IR pins the
app explicitly says **Not configured**; no physical IR protection is claimed.
Adapt the sensor interface for analog/I2C hardware rather than guessing digital
wiring. The ToF range sensor is independent of the digital IR obstacle inputs.

The server defaults to localhost. To use your phone, bind to the computer/Pi's
specific Wi-Fi IPv4 address with `--host YOUR_WIFI_IP`, open the printed address
on the same trusted Wi-Fi, and enter the terminal's pairing code. Phone state,
camera, and control endpoints require pairing; writes retain Host/Origin and
control-token checks. See [mobile setup](docs/MOBILE.md) for instructions and
connection troubleshooting. Hardware has not been physically tested.

### Component launch files

```sh
python3 scripts/run_camera.py --duration 10
python3 scripts/run_tires.py
python3 scripts/run_sensors.py --duration 10
```

These default to simulation and close resources on exit. `run_tires.py` exercises
bounded wheel pulses through the complete mock safety controller and ends with an
emergency stop. For real wheels use the integrated app with commissioned sensors.
Camera/sensor checks can access configured hardware without driving wheels:

```sh
python3 scripts/run_camera.py --hardware --config config.local.json --output /tmp/camera.jpg
python3 scripts/run_sensors.py --hardware --config config.local.json
```

The camera check needs the selected camera and its packages; the sensor check needs
a validated hardware configuration. They return failure when final readings are
unhealthy. Camera `--output` requires hardware capture. Use `python3 web_app.py --display --sound` to run the HDMI character with the same controller as the app. The original standalone `python3 main.py --mock` remains available; do not run two controllers against one robot.

## Run on a development computer

Python 3.10 or newer is required. Headless simulation and core tests need no packages:

```sh
python3 main.py --mock --headless --demo --duration 11
python3 -m unittest discover -s tests -v
```

The scripted demo starts inhibited, resets after healthy readings, enables following,
approaches a mock person, turns left, centers, reverses with simulated rear coverage,
triggers an edge stop, simulates manual repositioning
and reset, then completes a two-second focus session and a short break. The initial
sleeping state wakes immediately because the simulated person starts visible.
The demo never accesses physical outputs. Without `--demo`, all modes require an
operator reset (`X`) before movement. Headless runs have no keyboard controls;
use `--duration`, Ctrl+C, or SIGTERM to exit.
`--demo` rejects both `--hardware` and `--live-camera`; its scripted safety reset
and injected observations are exclusively for simulation.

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
| A | Toggle automatic following; initially disabled |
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

The default cat uses the supplied `CatMegaFree` PNGs directly. Idle and Box3
contain 10 and 4 frames respectively. Sleeping uses four explicit 64×64 regions
from `FreeSprites.png`; these come from a different cat style than Idle/Box3.
No running or jumping cycle was found. The upper tearful/reactive frames are not
used as fake happy/eating animations. `CatUIFree/free.png` is cropped for future
separate controls and never appears in the holographic window.

The earlier Microsoft Fluent cat is preserved under `assets/fluent_cat/` with its
license/source details; select `character_pack: "assets/fluent_cat"` to use that
legacy renderer explicitly. CatMegaFree rendering supports the requested countdown and temporary XP/level text.

The downloaded `CatPilot.blend` and texture are preserved but unused. No Blender
installation or model conversion is needed for the new cat. To prepare a different
licensed APNG/GIF/WebP once on a development computer, install
`requirements-assets.txt` in a virtual environment, then run:

```sh
python scripts/prepare_animation.py downloaded-animation.png assets/my_pet
```

Point `character_pack` to `assets/my_pet` in your JSON config. Preserve the source
asset's license alongside the generated sheet. Pillow is only needed for this
optional preparation step.

## Architecture and behavior

| File | Responsibility |
| --- | --- |
| `main.py` | Startup, event/control loop, command dispatch, shutdown |
| `config.py` | Hardware choices, thresholds, speeds and validation |
| `camera.py` | Camera adapters, body/face detection, annotated preview, latest observation |
| `attention.py` | Face-visibility coaching, grace period, snooze and reminder cooldown |
| `web_app.py` | Local robot control API, drive leases, preferences and session storage |
| `sensors.py` | Mock sensors, digital GPIO inputs, optional ToF adapters, range worker |
| `safety.py` | Independent cliff sampling, freshness checks, latch/reset and command watchdog |
| `motors.py` | Pure movement planner, slew limiting, motor lock and output adapters |
| `behaviors.py` | Six-state finite-state machine, tap reactions and sound events |
| `timer.py` | Nonblocking monotonic countdown |
| `display.py` | Replaceable character renderer and HDMI output |
| `sprite_character.py` | PNG atlas playback and state-specific cat effects |
| `audio.py` | Nonblocking generated tones or optional WAVs |

The Pygame/control loop runs at up to 30 Hz, the range worker at up to 20 Hz, vision
at up to 4 Hz, and safety polls digital cliff inputs at a target 100 Hz. Vision
keeps one observation instead of queuing frames; OpenCV uses one CPU thread and
320×240 frames by default. No neural networks, downloads, accounts or cloud calls
are used at runtime. Attention check-ins use the locally installed frontal-face cascade. Measure actual rates on your Pi and tune from evidence.

Sleeping → Greeting on person arrival or a tap; Greeting → Idle after two seconds.
Idle → Sleeping after inactivity without a person. `F` starts Focus; expiry records
a completed session and enters Break, with a notification. Break expiry or a tap
enters Celebration; after three seconds it returns to Idle. Focus and break timers
continue even if the person leaves. Tap during focus reacts without resetting the
timer. The standalone display counts sessions in memory and does not recover timers. The web controller persists completed sessions and recovers unfinished timers paused.
Automatic movement operates in Greeting and Idle, and stops during study, break,
sleep, and celebration. Mock manual pulses can demonstrate movement in any state.

## Person tracking and movement limitations

Hardware vision uses OpenCV's HOG/SVM full-body detector plus a frontal-face Haar cascade. When no body is found, a visible face supplies the tracking target. This is a practical CPU-only baseline requiring no
custom training. It chooses the largest detected body, falling back to the largest face, and smooths its normalized
horizontal center with an exponential moving average (`smoothing=0.4`). No detection
means an immediate stop intention; it does not coast on the previous location.

HOG often misses a seated person whose upper body or face is all the desk camera
sees. It also has false positives, poor low-light/occlusion performance, and no
identity tracking; the chosen target can change when several people appear.
Small frames reduce CPU cost but miss distant bodies. This is **not reliable
seated-user recognition**. Test camera placement before enabling following. The included face cue is sensitive
to pose and lighting; a fiducial adapter can replace tracking without changing motor safety.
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
is available, so motors remain inhibited; use the local web controller for an explicit operator reset, or wire a physical reset interface before considering headless operation.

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
CLI startup and unconfigured hardware refusal. Optional Pygame tests check cat playback timing, all six states, black background, and fallback rendering. Tests use standard-library mocks,
not GPIO. The full scripted simulation was also run headlessly and with SDL dummy
video/audio. All six states were rendered with Pygame and the four generated
sounds were exercised through a dummy audio driver. This verifies software paths,
not physical display geometry, audible sound, tracking accuracy or real stop times.

For a display-free SDL smoke run when Pygame is installed:

```sh
SDL_VIDEODRIVER=dummy SDL_AUDIODRIVER=dummy python3 main.py --mock --demo --duration 11
```

### Robot app checks

The Python suite also verifies face-visibility grace/cooldown/snooze behavior,
unknown camera signals, IR obstacle/invalid-input stops, manual driving in both
mode policies using mock outputs, release/lease expiry, delayed command ordering,
rear coverage restrictions, coaching preferences, and web API persistence.

For an optional browser interaction check, start `python3 web_app.py` in simulation,
leave it idle with healthy sensors, then run:

```sh
node scripts/check_robot_ui.mjs
```

This needs Node 22+ and local Google Chrome (`CHROME_BIN` overrides the executable).
It verifies pointer hold/release, keyboard driving, coaching and timer controls,
JavaScript errors, and desktop/mobile layout; it leaves the robot emergency-stopped.
It uses a temporary browser profile and writes screenshots there. It must only run
against a simulated robot. Neither these tests nor browser checks validate physical
CV accuracy, GPIO wiring, wheel direction, or stopping distance.

## Test wheels, person detection and the Pi speaker

For hardware testing without an animated character, run:

```sh
source .venv/bin/activate
python web_app.py --hardware --config config.local.json --sound
```

Open **http://localhost:8000** in the Pi browser. The Robot view shows detection status, wheel controls and safety readings. Settings
contains speaker and separate LED controls. There is no Pygame character
window without `--display`. Automatic following/facing are off by default; leave
`autonomy_enabled` false in the configuration for manual testing.

With the robot secured and wheels lifted, verify healthy sensors and click
**Reset safety latch**. Hold ↑ for forward or ↓ for reverse, and release to stop.
All manual directions use the same fixed motor power. Reverse requires verified rear sensor
coverage (`rear_verified`); faults still inhibit every direction. The person detection status
changes between **Person detected** and **No person detected** as you enter/leave
view. A camera failure shows **Camera unavailable** and inhibits movement.

Under **Robot speaker**, move **Volume** and release the slider to save the level,
then click **Test beep on robot**. This plays a short tone on the Pi's selected
speaker/headphone/HDMI/USB audio output, not on the browser device. 0% mutes all
robot tones; the level persists after restart. The Pi's OS output selection and
system volume also affect what you hear. If audio cannot initialize, the panel
reports it and disables the test button.

To try the same controls before hardware is configured:

```sh
python web_app.py --sound
```

Open **http://localhost:8000/?view=hardware** to select the Robot view directly
with mock wheels/sensors and real local sound. For a real-camera check with mock wheels use
`python web_app.py --live-camera --config config.local.json --sound` and the same
URL. The `?view=hardware` setting selects a view only; the hardware/simulation
badge always reflects the actual output mode.

To run a browser check of this simplified panel against an idle simulated server:

```sh
node scripts/check_robot_ui.mjs --hardware-view
```

It exercises forward/reverse/turn/release, the volume controls and beep when audio
is available, the simulated person indicator, edge stop/latch/reset, and desktop
and mobile touch layouts. It restores the previous volume and leaves the robot
emergency-stopped. This requires Node 22+ and local Google Chrome, like the full
browser check above; it refuses hardware mode.

The physical configuration requirements above still apply. This interface does
not bypass missing hardware, cliff monitoring, range validation, or rear coverage.

Open **Focus → Timer settings** to edit lengths in minutes or seconds and choose
a cycle count or study-time goal. For a quick simulation, set focus to 10 seconds,
break to 5 seconds and 2 cycles, save, then start. The separate
LED countdown and cat reactions use the same controller state; see
[web controls](docs/WEB_APP.md#quick-focus-and-break-test).
