# Deskbuddy

Deskbuddy is a Raspberry Pi 4 desk companion for CSCE 462. A front-facing screen
shows an animated cat while the controller runs study timers, local person
tracking, MPU6050 tap interactions, speakers, and safety-controlled wheels.
The web app is its phone/desktop control panel, with a responsive layout that
stacks dashboard, robot and settings panels on narrow screens. No cloud service is required.

Simulation is the default. Real GPIO access requires `--hardware` and a hardware
configuration. The current robot profile is `config.deskbuddy.json`; other
profiles under `config/examples/` are examples, not the final robot wiring.

## Run locally

Python 3.10 or newer is required. The headless simulator uses only the standard library.
For the cat display and Pygame audio:

```sh
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python web_app.py --demo --display
```

Open **http://localhost:8000**. Demo mode uses simulated hardware, short timers and
an in-memory database. It never opens real GPIO or the camera.

Other entry points:

```sh
python web_app.py                          # normal simulation; persistent SQLite data
python sprite_demo.py                     # cat-only animation preview
python main.py --mock --headless --duration 10
python scripts/check_setup.py --display --sound
```

Use Ctrl+C to stop. Run only one controller against physical hardware.
The root launch scripts remain stable; implementation code lives in `deskbuddy/`.

## Web interface

- **Focus:** tasks, session history, Start/Pause/Resume/Reset, presets (25/45/60 min
  focus, which also pick a 5/10/15 min break) and **Timer settings**. **Custom** lights up
  when a length isn't a preset; lengths are set in Timer settings.
- **Robot:** hold-to-drive, person/sensor status, **Follow person** (shown as
  **● Follow person: ON** in green when on), **Face person**, and emergency stop.
  A **🚶 Moving** tag appears in the header while the wheels turn.
- **Shop:** spend XP on permanent cat avatars and freely equip owned cats.
- **Settings:** robot volume and sound test, optional phone-use and face-visibility
  reminders, automatic facing, wheel-speed levels and lo-fi playback controls. Lo-fi
  plays through the robot speaker during focus and pauses for breaks; users can
  play, pause, stop, skip tracks and adjust volume.

Timer settings supports focus/break lengths in minutes or seconds and either a
cycle count or study-time goal. One cycle is **focus + break**. For example,
30-minute focus + 5-minute break repeated twice runs two complete cycles.
Time goals round up to whole cycles; pauses and celebrations add time.
Settings changes affect the next plan. Interrupted timers recover paused, with
the original cycle lengths and progress.

The default screen displays the original Mochi idle/box sprites, Pochi sleeping sprites,
and a Siamese jump loop while approaching a person. Focus shows a turning-page
book and a larger countdown. The cat is horizontally centered by its visible
artwork. The physical screen faces the user directly; no reflector is used.
Start the separate screen with `--display`; display setup is not exposed in the web UI.

Study and task rewards now earn spendable XP; every additional cat costs 25 XP.
The companion card shows the current cat and wallet. See [XP and avatars](docs/XP_AVATARS.md)
for reward rules, asset mapping, database migration and Pi verification.

Tasks, preferences, sessions and timer checkpoints use SQLite at
`data/productivity.sqlite3`. This directory and local databases are ignored by Git.
Timers keep running when the browser closes while the controller remains running.
Face visibility is a presence cue, not a measurement of concentration or identity.

Optional **Phone-use reminders** run during unpaused focus with the current Pi
`person` vision backend. Sustained phone detections near one visible person trigger
a hiss; the check-in approach is separately optional. Both default off. When approach
is on, the robot drives over using the follow approach, then backs away (see
[Robot movement](#robot-movement)). See [phone coach behavior and validation](docs/PHONE_COACH.md)
before demonstrating this prototype; object confusion and physical stopping distance
need real testing.

## Study sessions

```
Start focus → focus timer → celebration → break countdown
                                           │
                     more rounds left → next focus timer
                     last round → finish the study plan
```

- The robot profile enables `auto_advance_breaks`: the break counts down immediately after
  celebration. Double tap (1–3 taps are accepted) or press **Acknowledge break** to silence
  the reminder and send the robot back. Acknowledgement does not restart the countdown.
- If no tap arrives, break expiry sends the robot back and starts the next planned focus round.
  After the last break of a repeated plan the cat celebrates once more.
- Configurations with `auto_advance_breaks: false` retain tap-to-start breaks and next rounds.
- One focus + break (a single cycle) ends idle.
- Taps outside these moments: 1 = happy, 2 = excited, 3 = purr, 4+ = show the phone
  address and pairing code. A tap also wakes the sleeping cat.
- The cat sleeps at startup until it sees someone at the desk, is tapped, or the
  website's robot Stop/Start (reset) button is pressed. Away for 30 s → waiting
  (in its box); no one for 3 min → asleep.

## Robot movement

Everything goes through the motor safety controller (directional cliff interlock).

| Move | When | What it does |
|---|---|---|
| **Follow** | On from the first focus session, through later sessions, until the user presses **Follow person**; only that button changes it | Break starts: drives to the user. Break acknowledged or over: backs away to ~0.75 m (stops early at a rear edge, max 4 s). Parked during focus. No following outside study sessions |
| **Phone check-in** | Focus, phone reminders enabled | First hiss after 8 s stays parked. Follow-up 15 s later may approach if enabled, stays 8 s, then backs away. Double tap or 5 s of clear no-phone frames returns it immediately. Detection continues through 60 s of quiet after the follow-up; a new episode bypasses that quiet period. At most one approach per episode; a desk edge stops it |
| **Face person** | Website button (no cooldown); Automatic facing (if enabled) on arrival and break start while Follow is off, and at attention check-ins | Turns in place until the user is centred; gives up after 8 s. Never drives |
| **Celebration wiggle** | Focus complete, Follow on | A few short turns in place |

How the follower moves (`deskbuddy/follow.py`):
- Drives toward the user curving with the inside wheel slowed, and slows down while curving so the
  turn wins. Turns in place when the user is far off to the side.
- Turns only on **fresh** camera detections (never on a box the tracker is merely holding), and
  stops to look when driving 0.6 s without a fresh detection.
- **Adaptive turns:** if a turn didn't move the user in the image (motor stall), the next turns
  get longer (up to 2.5×); if it swung past the centre, shorter.
- If the camera misses the user during a break approach but the distance sensor sees something
  within 1 m straight ahead, it drives to it and stops at `follow_target_m` (0.20 m).
- After losing the user off one side while driving, it turns that way at once; if nobody is in
  view at the start, it peeks left and right before a full search.

## Vision

NanoDet receives RGB pixels with centered letterboxing, following the
[OpenCV Zoo reference demo](https://github.com/opencv/opencv_zoo/blob/main/models/object_detection_nanodet/demo.py).
Camera frames remain BGR for OpenCV face detection and previews; conversion happens only at
the NanoDet input. Returned boxes remove the padding and map back to the original image.

Person detection uses **NanoDet-Plus** (OpenCV Zoo, whole-body, works with the face out of view)
with **YuNet** faces at half resolution as a close-up fallback and for the presence reminder
(`"vision_backend": "person"`). About 2 frames/s on a warm Pi 4.

The robot profile uses **Emrecan's YOLO11m `phone_usage` model** for phone reminders
(`"phone_backend": "emrecan"`, confidence 0.45). Its exported ONNX weights and
source/hash manifest are in `assets/models/phone_usage_emrecan.*`. Inference runs
locally through OpenCV in a separate worker, only for stationary focus checks;
person tracking continues independently. Enable **Settings → Phone-use reminders**
as before. The first cue is still a hiss, with the existing follow-up/acknowledgement
behavior. The status panel names the active model.

The ONNX file must accompany the code when copying to the Pi. To recreate it on
a development machine, install `requirements-phone-training.txt` in an isolated
environment and run `python scripts/setup_phone_model.py`, then copy the resulting
ONNX and JSON files to the same `assets/models/` directory on the Pi. PyTorch and
Ultralytics are needed only for export; the deployed app uses `requirements-vision.txt`.
There are no model downloads at app startup. The installer pins and verifies the
[upstream Emrecan checkpoint](https://github.com/emrecanguldogan/Phone_Usage_Detection).

The camera on this robot is **mounted upside down**: `config.deskbuddy.json` sets
`"camera_rotate_180": true`. With the image rotated, the measured turn direction is
`"turn_invert": false` (`scripts/hardware/diagnostics.py steer`, 2026-11-29: person on the left ->
wheels (-1, 1)). Rotating the image also swaps left/right, so if `camera_rotate_180` ever changes,
re-run `steer` and update `turn_invert` with it. Check orientation and
detection with the robot's real detector (stop the app first):

```sh
python3 scripts/camera_check.py       # 6 frames as-is and rotated; saves /tmp/camera_check.jpg
```

For a phone that is not being recognized, the live Phone-use reminders panel reports raw
person/phone box counts, the highest phone score, and whether phone association failed.
To inspect the actual camera image, stop the controller first and run:

```sh
python3 scripts/check_phone_detection.py
```

This initializes no motors, prints raw detection results, and saves the highest-scoring frame
with body and phone boxes to `/tmp/phone_detection_check.jpg`. An already oriented image can
also be checked with `--image /path/to/frame.jpg`. A phone box without a body box is reported
separately from the model finding no phone; it cannot yet be associated with the user.

Legacy profiles using `"phone_backend": "nanodet"` use one extra close-up inference around a single person's body if the
full-frame pass has not found an associated phone. The crop gives smaller phones more pixels
at the same model input size and uses the existing score threshold. It preserves the full-frame
person target and is skipped while moving, when people are ambiguous, and when the crop would
be nearly full frame. This adds inference time; it does not establish improved accuracy across
phone angles or cases. Compare the same image locally with and without the extra pass:

```sh
python3 scripts/check_phone_detection.py --image photo.jpg --baseline --output /tmp/phone-baseline.jpg
python3 scripts/check_phone_detection.py --image photo.jpg --output /tmp/phone-closeup.jpg
```

The NanoDet close-up comparison does not apply to Emrecan. Emrecan observations
carry their own capture times: reused results do not count as new phone sightings,
and results older than `phone_timeout` (8 s) are unknown. The profile allows gaps
of up to 6 s between phone observations to accommodate the larger model while
requiring four distinct positives spanning at least 8 s. Actual Pi throughput
has not been measured; slow inference can increase time to the first reminder.

## Logs and tuning

Cliff GPIO callbacks apply the motor interlock before accessing camera or range data.
The follower also checks active movement against cliff and range readings on every control tick,
including between camera frames and during timed turns. In directional mode, a single edge
still permits movement away from it; invalid cliff readings or edges at both ends require
a manual safety reset after the sensors are healthy, even with `auto_rearm` enabled.

On the robot (`--hardware`), two logs are written to `data/` for tuning:

- `data/follow.log`: every follower decision (one line per camera frame): mission, status,
  person x/width (`held` = not a fresh detection), distance, edges and motor command.
- `data/companion.log`: presence and state changes and what caused them (camera, too-far
  person ignored, distance-sensor arrival).

Useful settings in `config.deskbuddy.json` / `deskbuddy/config.py`: `left_trim`/`right_trim`
(straight driving), `min_duty`, `kick_seconds`, `follow_target_m`, `retreat_distance_m`,
`retreat_max_seconds`, `person_score`, `presence_min_width`, `away_seconds`, `sleep_seconds`,
`camera_timeout`.

**Motor power:** with the motors on the Pi's 5 V pin the L298N leaves them about 3 V; turns and
starts often hum without moving and the Pi reports under-voltage. Power the L298N motor input
from a separate supply (power bank, or 4–6 AA cells with grounds joined) for reliable movement.

## Run on the Raspberry Pi

The robot runs on Raspberry Pi OS with the **system** Python and apt packages (no virtual
environment). Follow [setup and testing](docs/SETUP_STEPS.md) and the
[current hardware reference](docs/HARDWARE.md) for wiring.

**1. One-time setup**

```sh
sudo apt install python3-pygame python3-opencv opencv-data python3-gpiozero python3-lgpio \
    python3-picamera2 python3-smbus2 python3-pil alsa-utils i2c-tools
```

In `/boot/firmware/config.txt` (or `sudo raspi-config` → Interface Options) enable I2C for
the MPU6050 tap sensor, and set the Camera Module 3 explicitly, then reboot:

```
dtparam=i2c_arm=on
camera_auto_detect=0
dtoverlay=imx708
```

`i2cdetect -y 1` should then show the MPU6050 at `68`.

**2. Check the setup** (reads files and packages only; no motors or sensors):

```sh
cd ~/462/CSCE462_Project
python3 scripts/check_setup.py --hardware --config config.deskbuddy.json --display --sound
```

**3. Start the robot**

```sh
cd ~/462/CSCE462_Project
scripts/start_deskbuddy.sh
```

This runs `web_app.py --hardware --config config.deskbuddy.json --display --sound --host lan`
and restarts it 5 s after a crash. Open the printed address on the same trusted Wi-Fi and
enter the six-digit pairing code. The screen shows the address/code at startup; four taps
show it again. Localhost does not need pairing. See [phone access](docs/MOBILE.md).

**4. Start automatically at login** (the robot's normal setup): the desktop autostart entry
waits 5 s after login, runs `scripts/start_deskbuddy.sh` and writes its output to
`~/deskbuddy.log`. Check the `Exec` path in the file matches your checkout, then:

```sh
mkdir -p ~/.config/autostart
cp deploy/autostart/deskbuddy.desktop ~/.config/autostart/
```

Remove `~/.config/autostart/deskbuddy.desktop` to stop autostarting.

**Stop / restart.** Only one controller may run against the hardware, so stop it before any
diagnostic. In the terminal that started it press **Ctrl+C**. If it was autostarted (or is in
the background), stop the restart loop first, then the app:

```sh
pkill -f start_deskbuddy.sh
pkill -f "python3 web_app.py"
pgrep -af web_app.py        # nothing listed = stopped
```

Restart with `scripts/start_deskbuddy.sh` (or log out and back in for autostart). Code and
`config.deskbuddy.json` changes need a restart; `web/` files only need a page reload.

Current hardware mode uses directional cliff protection and automatic rearming
for non-operator faults. **Stop robot** remains latched until an explicit reset.
Verify sensor placement, polarity, signal voltages and stopping margins on the
assembled robot. Software configuration flags are not electrical measurements.

## Hardware diagnostics

These commands use the physical devices. **Stop the main controller first** (see above).
Lift the wheels off the desk for `motors`.

```sh
python3 scripts/hardware/diagnostics.py --help       # all modes
python3 scripts/hardware/diagnostics.py check        # one-shot sensors/IMU/camera/power check
python3 scripts/hardware/diagnostics.py watch        # live distance + cliff readings
python3 scripts/hardware/diagnostics.py motors       # each wheel forward/back (wheels lifted!)
python3 scripts/hardware/diagnostics.py straight     # 2 s forward: tune LEFT_TRIM / RIGHT_TRIM
python3 scripts/hardware/diagnostics.py tap          # tap detection
python3 scripts/hardware/diagnostics.py steer        # which way the robot turns (camera)
python3 scripts/hardware/diagnostics.py follow       # standalone person following
python3 scripts/camera_check.py                      # camera orientation + real person detector
python3 scripts/hardware/back_edge.py                # rear cliff test (reverses!)
```

The diagnostics share the active models, sprites and sound module; their tuning constants
(trims, turn pulses, camera rotation) are kept in step with `config.deskbuddy.json`.
Read-only component checks also remain in `scripts/run_camera.py` (uses the older HOG
detector), `scripts/run_sensors.py` and `scripts/read_cliffs.py`. `scripts/run_tires.py`
uses simulated wheels.

## Repository layout

| Location | Contents |
|---|---|
| `web_app.py`, `main.py`, `sprite_demo.py` | Stable launch commands |
| `deskbuddy/` | Controller, hardware adapters, study behavior, display, audio and web API |
| `assets/cats/` | Active base sprites, purchasable avatar pairs and browser UI artwork |
| `assets/models/` | One shared copy of each vision model |
| `artwork/source/shop-avatars/` | Original supplied avatar sheets; kept for provenance, not loaded at runtime |
| `artwork/source/legacy-cat-sprites/` | Original source sheets used for comparison and provenance |
| `artwork/gifs/` | Software-rendered presentation previews; not physical robot footage |
| `phonetraining/` | Local phone-detection training and evaluation images |
| `web/` | Browser HTML, CSS, JavaScript and licensed local font |
| `config.deskbuddy.json` | Current robot configuration |
| `config/examples/` | Unconfigured template and shared-cliff adapter example |
| `scripts/` | Preflight, simulation acceptance, browser and component checks, `camera_check.py` |
| `scripts/hardware/` | Physical robot diagnostics |
| `tests/` | Automated regression tests |
| `deploy/autostart/` | Optional Pi desktop autostart entry |
| `docs/` | Setup, wiring, web controls, animations and report references |
| `data/` | Local runtime data, training/evaluation outputs and tuning logs; ignored by Git |

Runtime sprites live only under `assets/cats/`. The separate `artwork/` folder
holds source packs and presentation GIFs, so these files are not confused with
the assets the robot loads. Furniture sheets were removed because the app has no
furniture feature. Old report GIFs that were removed from the repository are not
required by the application.

## Verification

```sh
python -m unittest discover -s tests
python scripts/demo_robot.py
python scripts/check_setup.py --display --sound --json
```

For actual browser interactions, start an idle simulated server, then run:

```sh
node scripts/check_robot_ui.mjs --url http://localhost:8000
```

The browser check exercises timer settings, repeated cycles, tasks, pairing-safe
controls and phone layouts. It refuses hardware mode and leaves simulated motors
stopped. It requires Node 22+ and Chrome, so run it from a laptop against the Pi's address
(Node is not installed on the robot). For headless display/audio verification,
set `SDL_VIDEODRIVER=dummy SDL_AUDIODRIVER=dummy` on the test server.
Mock tests do not verify actual wiring, detection accuracy or stopping distance.

More detail: [product purpose](docs/PROJECT_PURPOSE.md),
[robot behavior](docs/DESKBUDDY.md), [web controls](docs/WEB_APP.md),
[animations](docs/SPRITES.md), [software status](docs/SOFTWARE_STATUS.md),
and [course requirement coverage](docs/REQUIREMENTS.md).
