# Deskbuddy

Deskbuddy is a Raspberry Pi 3B+ desk companion for CSCE 462. A front-facing screen
shows an animated cat while the controller runs study timers, local person
tracking, MPU6050 tap interactions, speakers, and safety-controlled wheels.
The web app is its phone/desktop control panel. No cloud service is required.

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

- **Focus:** tasks, session history, Start/Pause/Resume/Reset, and **Timer settings**.
- **Robot:** hold-to-drive, person/sensor status, following, facing and emergency stop.
- **Settings:** sound, optional phone-use reminders, face visibility reminders and automatic facing.

Timer settings supports focus/break lengths in minutes or seconds and either a
cycle count or study-time goal. One cycle is **focus + break**. For example,
30-minute focus + 5-minute break repeated twice runs two complete cycles.
Time goals round up to whole cycles; pauses and celebrations add time.
Settings changes affect the next plan. Interrupted timers recover paused, with
the original cycle lengths and progress.

The screen displays the original Mochi idle/box sprites, Pochi sleeping sprites,
and a Siamese jump loop while approaching a person. Focus shows a turning-page
book and a larger countdown. The cat is horizontally centered by its visible
artwork. The physical screen faces the user directly; no reflector is used.
Start the separate screen with `--display`; display setup is not exposed in the web UI.

Tasks, preferences, sessions and timer checkpoints use SQLite at
`data/productivity.sqlite3`. This directory and local databases are ignored by Git.
Timers keep running when the browser closes while the controller remains running.
Face visibility is a presence cue, not a measurement of concentration or identity.

Optional **Phone-use reminders** run during unpaused focus with the current Pi
`person` vision backend. Sustained phone detections near one visible person trigger
a meow; brief approach movement is separately optional. Both default off. See
[phone coach behavior and validation](docs/PHONE_COACH.md) before demonstrating
this prototype; object confusion and physical stopping distance need real testing.

## Run on the Raspberry Pi

Follow [setup and testing](docs/SETUP_STEPS.md) and the
[current hardware reference](docs/HARDWARE.md). Install platform packages on the Pi:

```sh
sudo apt install python3-venv python3-pygame python3-opencv python3-gpiozero python3-picamera2 python3-smbus2 alsa-utils
python3 -m venv --system-site-packages .venv
source .venv/bin/activate
python scripts/check_setup.py --hardware --config config.deskbuddy.json --display --sound
scripts/start_deskbuddy.sh
```

The launcher uses the current hardware profile, cat display, cat sounds and
`--host lan`. Open the printed address on the same trusted Wi-Fi and enter the
six-digit pairing code. The screen shows the address/code at startup; four taps
show it again. Localhost does not need pairing. See [phone access](docs/MOBILE.md).

Current hardware mode uses directional cliff protection and automatic rearming
for non-operator faults. **Stop robot** remains latched until an explicit reset.
Verify sensor placement, polarity, signal voltages and stopping margins on the
assembled robot. Software configuration flags are not electrical measurements.

## Hardware diagnostics

These commands run on the Pi and may access physical devices. Stop the main
controller before using them. Support the robot with wheels lifted for motor tests.

```sh
python3 scripts/hardware/diagnostics.py --help
python3 scripts/hardware/diagnostics.py check
python3 scripts/hardware/diagnostics.py watch
python3 scripts/hardware/diagnostics.py tap
python3 scripts/hardware/diagnostics.py steer
python3 scripts/hardware/back_edge.py --help
```

The diagnostics share the active models, sprites and sound module. Read-only
component checks also remain in `scripts/run_camera.py`, `scripts/run_sensors.py`
and `scripts/read_cliffs.py`. `scripts/run_tires.py` uses simulated wheels.

## Repository layout

| Location | Contents |
|---|---|
| `web_app.py`, `main.py`, `sprite_demo.py` | Stable launch commands |
| `deskbuddy/` | Controller, hardware adapters, study behavior, display, audio and web API |
| `assets/cats/` | Sprite sheets used by the cat and browser UI |
| `assets/models/` | One shared copy of each vision model |
| `web/` | Browser HTML, CSS, JavaScript and licensed local font |
| `config.deskbuddy.json` | Current robot configuration |
| `config/examples/` | Unconfigured template and shared-cliff adapter example |
| `scripts/` | Preflight, simulation acceptance, browser and component checks |
| `scripts/hardware/` | Physical robot diagnostics |
| `tests/` | Automated regression tests |
| `deploy/autostart/` | Optional Pi desktop autostart entry |
| `docs/` | Setup, wiring, web controls, animations and report references |
| `data/` | Local runtime data; ignored by Git |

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
stopped. It requires Node 22+ and Chrome. For headless display/audio verification,
set `SDL_VIDEODRIVER=dummy SDL_AUDIODRIVER=dummy` on the test server.
Mock tests do not verify actual wiring, detection accuracy or stopping distance.

More detail: [product purpose](docs/PROJECT_PURPOSE.md),
[robot behavior](docs/DESKBUDDY.md), [web controls](docs/WEB_APP.md),
[animations](docs/SPRITES.md), [software status](docs/SOFTWARE_STATUS.md),
and [course requirement coverage](docs/REQUIREMENTS.md).
