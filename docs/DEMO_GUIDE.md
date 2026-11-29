# Software demonstration

## Launch safely in simulation

```sh
python web_app.py --demo --display --sound
```

Open http://localhost:8000. Demo mode uses simulated camera/motors/sensors, a
20-second focus, 5-second break and 3-second reminder grace period. It rejects
`--hardware` and `--live-camera`. Its SQLite data is in memory and disappears on exit.
The one controller owns the web app, optional cat window and audio.

## Presentation sequence

1. Show the Simulation label; explain that the sensor/vision observations are mock inputs.
2. In Robot, inspect healthy readings and select Reset safety. Hold/release a
   direction and show the wheel outputs return to zero.
3. Under Simulation controls, select Person centered and Far object, then Follow
   person. The separate cat window loops the Siamese jump during forward approach.
   Stop following to restore the original idle cat.
4. Open Focus → Timer settings. Choose 2 cycles with a 10-second focus and
   5-second break, save, and start. Show the page-turning book, larger countdown,
   cycle progress, pause/resume and automatic next focus after the first break.
5. Use Face signal on/off while focusing. Sustained face absence produces a
   reminder; a camera fault produces unknown status rather than a distraction claim.
6. In Robot, introduce a simulated cliff during a movement request. The default
   simulation latches motion off; clearing the input alone does not reset the latch.
7. Show the saved focus sessions and final plan completion. Reset cancels an
   unfinished plan rather than counting it as completed.
8. In normal persistent mode, pause a plan, restart and show that its current round
   recovers paused. Demo mode is intentionally temporary, so do not use it for this step.

A centered mock target is injected data, not evidence of measured physical turning
or navigation. Face visibility does not prove concentration.

## Reproducible checks

```sh
python -m unittest discover -s tests
python scripts/demo_robot.py
python scripts/check_setup.py --display --sound --json
```

The scripted demo uses no web port or hardware and writes
`data/validation/robot-demo.json`. It covers faults/reset, tap reactions, timers,
facing and paused recovery. For browser checks, start an idle simulated server and run:

```sh
node scripts/check_robot_ui.mjs --url http://localhost:8000
```

Node 22+ and Chrome are required. The check exercises timer settings, a full
repeated plan, tasks, display APIs, audio, control leases and phone layouts. It
leaves simulated motors stopped. Dummy SDL drivers permit automated display/audio
checks without opening physical windows or devices.

## Real camera or robot

For local camera processing with fake wheels, install `requirements-vision.txt`
and run `python web_app.py --live-camera --display`. The default camera is USB;
use `--config config.deskbuddy.json` for the Pi camera selection. No camera stream
is exposed in the browser.

For the assembled robot, follow [hardware](HARDWARE.md) and [setup](SETUP_STEPS.md),
then use `scripts/start_deskbuddy.sh`. Do not run a diagnostic or second controller
at the same time. Current hardware uses directional cliffs and configured automatic
rearming; operator Stop remains latched until reset. Physical voltage, coverage,
braking and camera accuracy still require measurements on the actual robot.
