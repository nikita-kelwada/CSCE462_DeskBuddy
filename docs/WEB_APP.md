# Pixel-style web controls

Start the local controller with simulated hardware:

```sh
.venv/bin/python web_app.py --sound
```

Open http://localhost:8000. The app has three views:

- **Focus:** add/edit/delete/complete tasks, select a task, type focus and break lengths
  in minutes or seconds, start/pause/resume/reset, and inspect sessions.
- **Shop:** XP balance, actual idle previews, permanent 25-XP unlocks and free equipping.
- **Robot:** explicit safety reset, hold-to-drive at one fixed speed, following/facing,
  person-detection status, cliff/IR/range readings, events, and mock fault inputs.
- **Settings:** robot volume/mute/test beep, optional browser chimes, presence
  reminders, optional phone-use reminders and automatic facing.

The visual system uses cream/peach/sage colours, square pixel-edged controls and
original paw/play/pause UI assets from `assets/cats/CatUIFree/free.png`. Headings
and numeric readouts use a locally bundled Pixelify Sans; body text uses the
system sans-serif. Font attribution/license are in `web/fonts/`. Nothing is
fetched from the internet at runtime.

## Separate LED screen and camera privacy

The web app contains no pet animation canvas, LED screenshot, or camera stream.
Vision processing still runs on the controller, but only its detection status is
shown. `/api/camera.jpg` remains unavailable.

Start the cat display with `--display` (and optionally `--fullscreen`). The display
is mounted vertically facing the user directly; no reflector is used. Screen
open/close, mirror/rotation and animation-status controls are no longer shown in
the web UI. The controller API retains them for integration and diagnostics.
SDL initialization/closing/rendering stays on the server's main thread.

Closing the LED window, including its native close button, parks manual movement
and leaves the controller, focus timer and speaker running. Mirror/rotate settings
persist locally and apply to the separate output. Startup `--display` and
`--fullscreen` options still work. The existing `deskbuddy/config.py` display geometry is
used; automatic monitor discovery/selection from the web app is not implemented.

The open/close commands park movement, without bypassing or resetting safety.
Switching away from Robot also stops manual driving. Arrow keys drive only in the
Robot view. Pointer/touch release, cancellation, blur, disconnect leases, sensor
faults and the existing watchdogs still stop the outputs.

## Quick focus and break test

In **Focus**, open **Timer settings**. Set Focus length to **10 Seconds**, Break
length to **5 Seconds**, choose **Number of cycles**, set **Cycles** to **2**, and
click **Save settings**. Click **Start focus** on the main timer card.

The plan runs focus → celebration → break → focus → celebration → break, then
celebrates completion and returns to idle. One cycle means one focus plus one
break, including the final break. The main card shows the current cycle. Pause
and resume work in either timed phase; Reset cancels the rest of the plan.

For a longer block, choose **Study time goal** and enter hours. Whole cycles round
up to cover the goal: 25-minute focus + 5-minute break × 10 = five hours; with
30-minute focus + 5-minute break, five hours requires nine cycles (5h15m).
The dialog previews the actual total. Pauses and celebrations add time.

Lengths may be 1 second to 120 minutes; plans support 1–100 cycles and time goals
up to 24 hours. Preferences are stored in SQLite. Changing settings during a plan
only affects the next plan. After a controller restart the current round and its
original lengths recover paused; restarting during a focus celebration recovers
the upcoming break paused without recording the focus twice.

With `--display`, the top-right countdown reads the same timer as the dashboard.
Pause freezes the countdown while the cat keeps animating; reset hides it. Focus
completion celebrates before entering the break. Task completion shows its brief
XP notification without replacing the animation.

For the connected Pi HDMI screen, run the controller on the Pi's desktop:

```sh
.venv/bin/python web_app.py --sound --display --fullscreen
```

The browser may run on another computer, but the Pygame output is on the machine
running Python. Default geometry is 800×480, configurable in `deskbuddy/config.py`/local JSON.
This does not verify a physical monitor; test its placement on the Pi.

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
The XP wallet and avatar shop extend the existing completion hooks and timer
recovery. See [XP and avatars](XP_AVATARS.md) for rewards, migration and Pi checks.
No furniture, levels or pet-care meters are implemented.

## Verification

```sh
.venv/bin/python -m unittest discover -s tests -v
node scripts/check_robot_ui.mjs --url http://localhost:8000
```

The browser check refuses real hardware mode. Use an idle simulation with healthy
mock signals; it tests actual task forms/editing, typed lengths, short focus/break completion and pause/resume,
volume/mute/beep availability, display open/close and mirror APIs, mouse and
touch driving, cliff latch/reset, stop-on-navigation, hidden drive keys outside
Robot, and layouts at 320/390/768 pixels. It also checks that the web page contains
no camera/pet preview and makes no camera image requests. It restores volume and
leaves motors emergency-stopped.

Browser verification requires Node 22+ and Chrome. For automated LED/audio tests
without opening physical windows/devices, start the simulated server with
`SDL_VIDEODRIVER=dummy SDL_AUDIODRIVER=dummy`. Those checks do not validate a real
Pi display, audible output, GPIO wiring or stopping distance.

## Optional phone-use reminders

In Settings, enable **Phone-use reminders**. **Approach on check-in** is a separate
opt-in. Both settings persist in SQLite. Snooze pauses the feature for five minutes;
a double tap during focus also snoozes it. Phone reminders suspend the legacy
face visibility reminders to avoid treating looking down as distraction.
See [behavior, limitations and the camera-only test](PHONE_COACH.md).
