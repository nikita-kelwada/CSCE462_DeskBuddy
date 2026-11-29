# CSCE 462 software requirement coverage

| Capability | Implementation | Verification |
|---|---|---|
| Person tracking | `deskbuddy/hardware.py`, `deskbuddy/camera.py` | Vision and hardware-adapter tests |
| Forward/reverse/turn/stop | `deskbuddy/motors.py`, `deskbuddy/hardware.py` | Planner and adapter tests |
| Desk-edge protection | `deskbuddy/safety.py`, `deskbuddy/sensors.py` | Controller, directional-cliff and integration tests |
| Digital sensors and range | `deskbuddy/sensors.py`, `deskbuddy/hardware.py` | Hardware-adapter and shared-input tests |
| Cat states and reactions | `deskbuddy/behaviors.py`, `deskbuddy/cat_effects.py` | Deskbuddy behavior and all-state rendering tests |
| Focus and break plans | `deskbuddy/timer.py`, `deskbuddy/behaviors.py` | Timer, cycle, pause and reset tests |
| Recovery and storage | `deskbuddy/web_app.py` | Session-recovery and SQLite persistence tests |
| Tap and audio | `deskbuddy/hardware.py`, `deskbuddy/audio.py`, `deskbuddy/cat_sounds.py` | Mock I2C tap and audio tests |
| Separate front-facing display | `deskbuddy/display.py`, sprite modules | Rendering, animation and combined-launch checks |
| Remote control and pairing | `deskbuddy/web_app.py`, `web/` | HTTP, pairing and browser interaction checks |
| Safe lifecycle | `deskbuddy/main.py`, `deskbuddy/safety.py` | Watchdog, shutdown and failure-path tests |
| Optional desktop startup | `deploy/autostart/deskbuddy.desktop` | Template supplied; actual installation is a Pi setup task |
| Hardware-free development | Mock adapters, root launchers and `scripts/` | Unit suite, scripted demo and browser checks |

Use the root `config.deskbuddy.json` for the final robot. Generic/alternative
profiles are explicitly separated in `config/examples/`. The final display faces
the user directly; no reflector is required. MPU6050 taps are implemented.

See [software status](SOFTWARE_STATUS.md), [setup](SETUP_STEPS.md),
[hardware assignments](HARDWARE.md) and [demo guide](DEMO_GUIDE.md).
Automated results establish software behavior, not an assembled-project completion
percentage or measured physical reliability.
