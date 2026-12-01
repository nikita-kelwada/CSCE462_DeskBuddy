# DeskBuddy on the real robot

Step-by-step testing walkthrough: [SETUP_STEPS.md](SETUP_STEPS.md).

This is the integrated build: the hardware code from `scripts/hardware/diagnostics.py` (tested on
the robot) running inside the app's state machine, web app and cat display.

## Run it

```sh
scripts/start_deskbuddy.sh          # hardware + cat display + cat sounds + web app on Wi-Fi
```

It answers phones on any network the Pi is on (`--host lan`). The address and **pairing code**
appear at the bottom of the robot screen for 3 minutes after start (**4 taps** shows them
again). Paired phones stay paired for 30 days, across reboots. The equivalent manual command is
`python3 web_app.py --hardware --config config.deskbuddy.json --display --sound --host lan`.

Safer ways to try things:

| Command | What is real |
|---|---|
| `python3 web_app.py --demo --display --sound` | nothing (full simulation) |
| `python3 web_app.py --live-camera --config config.deskbuddy.json --display` | camera only, motors simulated |
| `python3 web_app.py --hardware --config config.deskbuddy.json --display --sound` | everything |

**Autostart on boot** (optional): `mkdir -p ~/.config/autostart && cp deploy/autostart/deskbuddy.desktop ~/.config/autostart/`.
Log goes to `~/deskbuddy.log`. Delete the file from `~/.config/autostart` to turn it off.

## Use cases

| Use case | How it works |
|---|---|
| Greeting | Sleeping or waiting cat + person seen by the camera **or** something approaching the HC-SR04 inside `presence_range_m` → hop, "Hi!" / "Welcome back!", trill |
| Focus companion | Set lengths and cycles in **Timer settings**, then start focus in the web app. The cat reads a book with turning pages; countdown top-right. The robot stays parked. |
| Session completion | Focus timer ends → confetti, "Session complete!", meow; little wiggle dance if Follow is on |
| Break reminder | Then BREAK: "Break time!" + a mew every 1.5 s (max `break_alert_seconds`) until you **tap once** or press *Got it* in the web app. If Follow is on it drives over to you first. |
| Presence detection | Nobody seen for `away_seconds` → WAITING ("waiting…", "?"). Coming back → "Welcome back!" |
| Tap interaction | MPU6050: At a waiting session boundary, **1 tap** starts the break or next focus round silently. Otherwise **1 tap** is happy (hearts), **2 taps** excited (stars) / snooze focus check-ins, **3 taps** purr, **4+ taps** show the phone address + code. Tapping a sleeping cat = surprised "!" + wakes up. |
| Idle / sleep | No activity for `sleep_seconds` → sleeping cat (gradual: idle → waiting → sleeping) |
| Sound interaction | not implemented (no microphone on this build) |

Taps are ignored while the speaker plays or the wheels move, because both shake the frame.

## Movement and safety

* **Follow person** (Robot tab) turns on the `scripts/hardware/diagnostics.py` follow behaviour: search in small
  turning steps, curve toward the person, stop at `follow_target_m` (25 cm) or when a face
  fills the frame, re-face if they move. It parks during focus and while sleeping.
  `follow_enabled: true` in the config turns it on at startup.
  While both wheels drive forward toward the person, the screen loops the Siamese
  jump from `AllCatsDemo` (13 frames, 10 FPS). Stopping, reversing or turning in
  place ends the jump and restores the existing Mochi idle animation. Focus and
  sleep retain their existing animations. The focus countdown uses larger text.
* **Cliffs are directional** (`cliff_mode: directional`): a front edge blocks any forward wheel
  motion and brakes immediately (GPIO callback); a back edge blocks reversing. Edges front
  **and** back = robot lifted → stop. After a front edge, following backs off once and
  afterwards only turns to face you, like `scripts/hardware/diagnostics.py`.
* `auto_rearm: true`: sensor/camera hiccups stop the wheels and then clear automatically.
  **Stop robot** (web) is latched until **Reset safety**.

## First-run checklist on the robot

1. **Steering direction**: `python3 scripts/hardware/diagnostics.py steer` prints
   `TURN_INVERT = True/False`. Copy it into `turn_invert` in `config.deskbuddy.json`.
2. **Straight driving**: trims are `left_trim` / `right_trim` (from `scripts/hardware/diagnostics.py`: 1.0 / 0.74).
3. **Cliff sensors**: the web Robot tab shows each sensor. On the first integration check
   `front_right` read *edge* while the others read table: check its height/angle.
4. **Display orientation**: the screen is vertical and faces the user directly. Keep
   `mirror: false`; set `rotate_180` in the configuration only if mounting requires it.
5. **Volume**: Settings tab (cat sounds use the Pi 3.5 mm jack, `audio_device`).

## Files added for the integration

| File | Purpose |
|---|---|
| `deskbuddy/hardware.py` | L298N trimmed driver (min duty, kick, brake), HC-SR04, MPU6050 taps, YuNet camera tracker, all from `scripts/hardware/diagnostics.py` |
| `deskbuddy/follow.py` | `run_follow` rewritten as a non-blocking step (missions: follow / come / wiggle) |
| `deskbuddy/cat_effects.py` | Per-use-case animations drawn around the sprite cat |
| `deskbuddy/cat_sounds.py` | Shared cat-sound synthesizer (real recordings: `assets/cat_sounds/<name>.wav`) |
| `config.deskbuddy.json` | Pins from the pin sheet + tuning from `scripts/hardware/diagnostics.py` |
| `tests/test_deskbuddy.py` | Use cases, follower, directional cliffs, adapters |
| `scripts/start_deskbuddy.sh`, `deploy/autostart/deskbuddy.desktop` | Launcher and optional autostart |
