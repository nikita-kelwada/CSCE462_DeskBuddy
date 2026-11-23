# Software readiness and remaining integration

This document describes implemented software and its evidence. It does not assert
that 80% of the assembled project is complete. The course rubric applies to the
whole robot, including fabrication, wiring, integration, and physical testing.

## Implemented

| Capability | Implementation | Verification |
|---|---|---|
| Pomodoro lifecycle | Focus, pause/resume/reset, break, celebration | Unit/API tests; integrated demo |
| Interrupted-session recovery | Checkpoint every second; recover paused, never count downtime | Recovery tests; integrated demo |
| Attention cue | Local frontal-face visibility, grace period, cooldown, snooze | Deterministic behavior tests; OpenCV/video smoke |
| Autonomous movement | Short camera-guided facing turns on arrival, check-in, or break; explicit Face me and Park | Pure planner/API tests; simulated motor trace |
| Large-robot behavior | Park by default; automatic cues rotate only, no autonomous translation | Planner tests; all motion must pass safety |
| Remote driving | Phone/desktop hold-to-drive, large controls, release/cancel/view-change stop, 0.3-second lease | API tests and browser touch/keyboard checks |
| Phone connection | Opt-in private Wi-Fi binding, code pairing, expiring sessions, request protections | Pairing/security tests and browser pairing check |
| Stale/multiple controllers | Per-client sequence, active driver ownership, authorization epoch revoked by stop/reset/mode changes | API tests |
| IR/cliff protection | Independent polling, latched inhibit, healthy settling and explicit reset | Controller tests and integrated fault demo |
| Range and vision failures | Invalid/stale observations inhibit outputs; attention becomes unknown | Safety tests; generated-video failure test |
| Physical button/tap | Idle starts focus; focus acknowledges/snoozes; break acknowledges completion | Integrated demo; GPIO input adapter test |
| Companion display/audio | Local sprite/procedural display, expressions, notifications | All-state rendering and startup smoke tests |
| Combined system | One process owns web, display, camera, sensors and motors; SDL stays on main thread | Bounded display/web/audio startup test |
| Deployment tooling | Read-only preflight, component checks, example configuration, service template | CLI tests and local execution |

The OpenCV smoke test uses a generated blank video and actual detection/JPEG code.
The face-target fallback test injects a detector result. Neither demonstrates
accuracy on a seated user. Browser and integration tests use mock motor outputs;
they do not measure travel, turning angle, braking, or edge stopping distance.

## Hardware choices that still need confirmation

The checkout currently implements a Raspberry Pi controller. It has no confirmed
separate MCU board or MCU firmware target. Do not claim firmware is complete for
an Arduino/ESP32/other board until the board and responsibilities are identified.

Existing supported adapters:

- Motor driver: GPIO Zero two-input PWM interface; EN/STBY and any additional
  driver signals must be resolved for the actual driver. The `l298n_shared_enable`
  adapter additionally controls one GPIO shared by L298N ENA/ENB, off on stop.
- Camera: USB/OpenCV or Raspberry Pi Camera/Picamera2.
- Cliff and obstacle IR: configured digital GPIO inputs with independent polarity.
- Range: HC-SR04 with bounded fresh echo capture and mandatory Echo voltage
  protection confirmation, Adafruit-compatible VL53L0X, or a bounded plugin.
- Tap/button: optional digital GPIO input.

The supplied parts list identifies L298N, TCRT5000/LM393, HC-SR04, Camera Module 3,
and MPU6050. Known connections are recorded in `config.pi3b-l298n.example.json`;
the shared front/rear cliff pairs are represented as GPIO26/GPIO21 inputs and
require each member's edge signal to be physically verified before arming. Echo
voltage reduction, module output voltage, enable jumpers, sensor polarity, wheel
side/direction and coverage still need physical confirmation. MPU6050 tap sensing
is not implemented by the digital tap adapter. An analog IR sensor, another motor
interface, or a separate MCU will require changes. See [hardware setup](HARDWARE.md).

## Physical work and validation still required

- Finish enclosure fabrication and mechanically secure the electronics/sensors.
- Complete rated power connections, permanent wiring, and required soldering.
- Verify sensor polarity, disconnection behavior, and full swept footprint coverage.
- Verify motor directions, wheel clearance, actual turn duration, and stop margins.
- Evaluate seated-user camera placement and false/missed attention cues.
- Test loaded motion, power faults, restart, signal loss, and end-to-end operation.

These are real integration tasks, not automatically “minor testing.” Completing
the software prototype does not by itself satisfy the 80% project milestone.

## Reproduce verification

```sh
.venv/bin/python -m unittest discover -s tests -v
.venv/bin/python scripts/demo_robot.py
.venv/bin/python scripts/check_setup.py --live-camera --display --sound
```

Use `python3` if your packages are installed there instead. Vision/display tests
skip when optional dependencies are absent; the project's virtual environment has
both installed. The integrated demo produces `data/validation/robot-demo.json`
with passed/failed checks and a timestamped state/motor trace.

To check the actual browser interactions, run a simulated idle server and then:

```sh
node scripts/check_robot_ui.mjs
```

See [DEMO_GUIDE.md](DEMO_GUIDE.md) for presentation steps and camera-only testing.
