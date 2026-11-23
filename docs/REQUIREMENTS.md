# CSCE 462 software requirement coverage

The Mobile Holographic Desk Companion is an integrated Python application for a
Raspberry Pi 3B+. Simulation is the default; physical integration still requires
confirmed components, pin assignments, and supervised commissioning. Existing
display prototypes, sprites, and the optional web controller are retained.

| Requested capability | Implementation | Software evidence |
| --- | --- | --- |
| Lightweight person tracking | `camera.py`: USB/OpenCV and Picamera2 adapters, HOG body detector, Haar face fallback, horizontal smoothing, latest observation worker | `tests/test_vision.py`; stale/lost target planner tests |
| Forward, reverse, left, right, stop and speed adjustment | `motors.py`: GPIO Zero adapter, mock output, slew limits, pure camera/range planner | Planner and motor tests in `tests/test_controller.py` |
| Safe following distance | `decide_motion()`: configurable turn deadband and near/far range thresholds; reverse requires verified coverage | Range, turn, reverse and lost-target tests |
| Desk edges and failed sensors override movement | `safety.py`: independent polling, latched stop, freshness validation, command watchdog and explicit settled reset | Safety and threaded integration tests; acceptance demo |
| Black-background holographic character | `display.py`: procedural Pygame character, six state expressions, mirror, rotation, offsets and fullscreen; optional local sprite renderer | `tests/test_sprite_character.py`; SDL dummy display run |
| Sleeping, Greeting, Idle, Focus, Break, Celebration | `behaviors.py`: person, tap, inactivity, explicit interaction and timer transitions | Behavior tests and integrated focus/break demo |
| Configurable nonblocking timers | `timer.py` and `config.py`; optional web pause/resume and recovery | Timer, state transition and session recovery tests |
| Tap and sound feedback | `sensors.py`: mock and optional debounced digital tap; `audio.py`: generated tones and optional WAVs | Behavior tests, mock physical-tap demo and SDL dummy audio run |
| Responsive integration and clean shutdown | `main.py`: separate range, camera and safety workers, main display/control loop, signals, cleanup and emergency stop | Startup, blocked-driver, stalled-controller and shutdown tests |
| Boot startup | `systemd/desk-companion.service`: non-root service template, mock default, restart limits and SIGTERM | Template supplied; installation and boot remain Pi integration tasks |
| Hardware-independent development | Mock camera/sensors/motors; headless mode needs only Python's standard library | Full test suite and scripted mock demos |
| Keyboard controls and debugging | `main.py` / `display.py`; movement pulses, sensor faults, target position, states, timers, reflection controls, `--debug` | README keyboard table; integrated demo and launch tests |
| Hardware choices remain configurable | `config.py`, deliberately unconfigured `config.example.json`, optional requirements files and ToF plugin interface | Configuration validation and unconfigured-hardware refusal tests |
| Assets, dependencies and setup guidance | `assets/`, `requirements*.txt`, README Raspberry Pi and development instructions | Local dependency preflight; renderer fallback tests |

The supplied hardware now also has L298N shared-enable and HC-SR04 adapters with
mocked GPIO tests for gate shutdown, initialization failure, fresh echo timing,
missing/stuck/invalid echoes, and pin collisions. See [hardware setup](HARDWARE.md)
for the known pin map and shared cliff-line commissioning. The MPU6050 needs an
I2C tap adapter; it is not supported by the current digital tap input.

## Reproduce the checks

From the repository root, using the existing environment:

```sh
.venv/bin/python -m unittest discover -s tests -v
.venv/bin/python main.py --mock --headless --demo --duration 11
SDL_VIDEODRIVER=dummy SDL_AUDIODRIVER=dummy .venv/bin/python main.py --mock --demo --duration 11
.venv/bin/python scripts/demo_robot.py
.venv/bin/python scripts/check_setup.py --display --sound --json
```

For a fresh environment follow the README setup instructions. Pygame is required
for display/audio; OpenCV is required only for real-camera processing and vision
tests. Missing optional packages cause their tests to skip. The simulation has no
runtime cloud dependency or asset download.

The standalone demo explicitly resets simulated safety, enables following, turns
toward an injected target, approaches/reverses as range changes, trips a cliff,
clears and manually resets the simulated fault, then runs focus, break and
celebration. It rejects real hardware and live-camera modes. The regression test
checks actual mock wheel outputs, including zero output during the cliff fault.
In ordinary operation the operator must inspect/reset safety and enable following.

To use only the procedural placeholder character, set `"character_pack": ""` in
a JSON configuration and pass `--config PATH`. No external character art is needed.

## Verification limits and integration assumptions

No physical hardware has been tested. Mock PWM values do not establish actual
speed, motor direction, stopping distance, or sensor coverage. SDL dummy drivers
verify rendering/audio code without testing HDMI geometry or audible output.
Generated-video vision tests verify OpenCV execution; injected detections verify
tracking decisions. Neither measures person-detection accuracy. HOG/Haar can miss
seated or occluded users; the nearest ToF return may belong to another object.

Before driving physical motors, provide the actual motor driver and enable wiring,
BCM pin assignments, digital sensor models/polarity, ToF model/library, camera
type, and display/audio configuration. Verify the swept footprint and rear coverage
before allowing the corresponding motions. Other electrical interfaces require
new adapters. A fault requires manual inspection and reset; the controller never
automatically backs away from an edge into an unverified area.

The README describes commissioning and systemd installation. The service is a
template and has not been installed or enabled here. Raspberry Pi performance,
physical stop margins, and reflector alignment must be measured on the assembled
robot. See [software readiness](SOFTWARE_STATUS.md) for the remaining physical work.
