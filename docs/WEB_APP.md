# Pixel-style web controls

Start the local controller with simulated hardware:

```sh
.venv/bin/python web_app.py --sound
```

Open http://localhost:8000. The app has three views:

- **Desk:** add/edit/delete/complete tasks, select a task, type focus and break lengths
  in minutes or seconds, start/pause/resume/reset, and inspect sessions.
- **Robot:** explicit safety reset, hold-to-drive at one fixed speed, following/facing,
  person-detection status, cliff/IR/range readings, events, and mock fault inputs.
- **Settings:** robot volume/mute/test beep, optional browser chimes, LED window
  open/close, reflector mirroring/rotation, presence reminders and automatic facing.

The visual system uses cream/peach/sage colours, square pixel-edged controls and
original paw/play/pause UI assets from `CatMegaFree/CatUIFree/free.png`. Headings
and numeric readouts use a locally bundled Pixelify Sans; body text uses the
system sans-serif. Font attribution/license are in `web/fonts/`. Nothing is
fetched from the internet at runtime.

## Separate LED screen and camera privacy

The web app contains no pet animation canvas, LED screenshot, or camera stream.
Vision processing still runs on the controller, but only its detection status is
shown. `/api/camera.jpg` remains unavailable.

**Open LED screen** requests a separate Pygame window on the robot's desktop.
SDL initialization/closing/rendering happens on the server's main thread. This
requires a connected display and a working desktop session on the controller.
If it cannot open, the app reports the error without stopping the controller.
It does not open a popup on the phone/browser device.

Closing the LED window, including its native close button, parks manual movement
and leaves the controller, focus timer and speaker running. Mirror/rotate settings
persist locally and apply to the separate output. Startup `--display` and
`--fullscreen` options still work. The existing `config.py` display geometry is
used; automatic monitor discovery/selection from the web app is not implemented.

The open/close commands park movement, without bypassing or resetting safety.
Switching away from Robot also stops manual driving. Arrow keys drive only in the
Robot view. Pointer/touch release, cancellation, blur, disconnect leases, sensor
faults and the existing watchdogs still stop the outputs.

## Quick focus and break test

In **Desk**, set Focus length to **10**, select **Seconds**, set Break length to
**5**, select **Seconds**, then click **Save lengths** and **Start focus**.
Both fields stay visible; valid lengths are 1 second to 120 minutes each. Ordinary
sessions use the same fields with Minutes selected. Unsaved edits survive polling.
Changes apply to the next session and never replace a running countdown.

Open the LED screen from Desk or Settings. During focus, its top-right countdown
uses the same timer as the dashboard. Pause freezes the countdown while the cat
keeps animating; reset hides the countdown. After 10 seconds the dashboard enters
the 5-second break, the LED countdown disappears, and the cat plays its existing
celebration clip after finishing its current cycle. No working scene is added.
Task completion shows its brief XP notification without replacing the animation.
**Settings → Cat animation** reports the actual clip drawn by the LED renderer.
Sleep/Wake controls the same renderer. Missing Dance/Excited sheets still use the
existing box celebration fallback; no new sprite art is fabricated.

For the connected Pi HDMI screen, run the controller on the Pi's desktop:

```sh
.venv/bin/python web_app.py --sound --display --fullscreen
```

The browser may run on another computer, but the Pygame output is on the machine
running Python. Default geometry is 800×480, configurable in `config.py`/local JSON.
This does not verify a physical monitor or reflector; test their placement on the Pi.

Manual web driving uses the minimum of configured forward/reverse/turn power
limits for every direction (18% with the default configuration). Client requests
cannot change that power. Acceleration limiting, safety stops and reverse coverage
checks remain active. This is fixed motor power, not closed-loop measured tire speed.

## Task editing and preferences

Editing a task changes its title/project while preserving its ID, completion
state and selected-task identity. Existing tasks/sessions are retained. The app
uses the existing SQLite database and token/origin/pairing protections. Saved timer
lengths apply to the next session; changes never silently alter an active session.

New API commands:

```text
POST /api/tasks    {"action":"edit","id":1,"title":"Lab report","project":"CSCE 462"}
POST /api/display  {"action":"open"}
POST /api/display  {"action":"close"}
POST /api/display  {"action":"settings","mirror":true,"rotate_180":false}
```

`GET /api/state` reports requested/actual display state and any display error.
No new habits, XP ledger, pet-care system or gameplay was added as part of this UI
change. Existing completion display hooks and timer recovery remain in place.

## Verification

```sh
.venv/bin/python -m unittest discover -s tests -v
node scripts/check_robot_ui.mjs --url http://localhost:8000
```

The browser check refuses real hardware mode. Use an idle simulation with healthy
mock signals; it tests actual task forms/editing, typed lengths, short focus/break completion and pause/resume,
volume/mute/beep availability, separate LED open/close, mirror settings, mouse and
touch driving, cliff latch/reset, stop-on-navigation, hidden drive keys outside
Robot, and layouts at 320/390/768 pixels. It also checks that the web page contains
no camera/pet preview and makes no camera image requests. It restores volume and
leaves motors emergency-stopped.

Browser verification requires Node 22+ and Chrome. For automated LED/audio tests
without opening physical windows/devices, start the simulated server with
`SDL_VIDEODRIVER=dummy SDL_AUDIODRIVER=dummy`. Those checks do not validate a real
Pi display, reflector, audible output, GPIO wiring or stopping distance.
