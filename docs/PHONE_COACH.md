# Optional phone-use check-ins

This feature is a prototype phone-presence reminder during focus. It cannot infer
whether a person is studying or whether their phone use is useful. A visible
phone can be a calculator, reference or study tool. No-phone detection is not
proof of attention. No claim of measured recognition accuracy is made.

## Implemented behavior

- **Settings → Phone-use reminders** enables the feature; default is off.
  It runs only during an unpaused Focus phase. Breaks, idle, sleep and pause
  suspend it and clear pending motion/evidence.
- The current Pi profile uses `vision_backend: "person"`. One NanoDet inference
  supplies COCO class 0 (person) and class 67 (cell phone); no new model, service
  or subscription is required. The legacy HOG/YuNet-only backend does not assess
  phone presence and reports unknown.
- Assessment needs exactly one fresh body detection of sufficient apparent size.
  A phone's center must fall inside the person's box, expanded 15% horizontally,
  5% above and 10% below. This is spatial association, not hand/identity tracking.
  Multiple people, face-only fallback, held boxes and lost/stale targets produce
  unknown and no reminder. The largest visible person is used for steering;
  phone coaching parks when phone assessment is ambiguous.
- At the default threshold, phone confidence must exceed **0.55**, with at least
  **four distinct positive camera frames spanning 12 seconds**, without a
  negative/unknown/off-center frame or a gap longer than `camera_timeout`.
  Control-loop ticks cannot count the same camera frame repeatedly. Movement
  clears evidence; assessment waits 0.8 seconds after the last motor output.
- **The robot profile (`config.deskbuddy.json`) uses `phone_score` 0.25 and
  `phone_grace_seconds` 8.** Measured on the robot 2026-11-29 with the camera at
  table height: a phone held up at chest height scored 0.20-0.44 (never 0.55);
  with no phone in view the score never exceeded 0.12. At 0.25 the longest
  unbroken run was 9.4 s, so 12 s never triggered. `--demo` overrides the grace to 3 s.
  The robot profile also shortens the phone check-in cooldown to 60 s
  (`phone_cooldown_seconds`) so the check-in can be shown again during a demo.
- A qualifying detection sends an event, notice reaction and `phone_reminder`
  sound (a meow with the robot's `cat` audio backend). Further reminders have a
  **120-second cooldown**. The timer keeps running; no focus score or penalty is
  inferred. Enable robot audio (`--sound`, as in the Pi launcher), unmute it and
  verify the speaker. Browser chimes are separate from the robot meow.
- While enabled during focus, an off-center visible person can trigger short
  facing turns after one second: at most 0.6 seconds per turn, with a minimum
  three seconds between turn starts. It stops when centered and does not search
  blindly after losing the person. Movement still needs fresh valid range data.
  There is no pan/tilt hardware; the whole robot rotates. A person leaving the
  camera view cannot be tracked until they are seen again.
- **Approach on check-in** is a separate default-off preference. After a reminder,
  it permits up to two seconds of forward movement while centered, stopping at
  `max(near_m, follow_target_m)` or on target/sensor loss. It never reverses for
  this feature. This is a short check-in, not guaranteed arrival at the user.
- Facing/approach requests are capped at 0.3 command power and the corresponding
  configured speed limit. The L298N driver still applies its existing trims,
  minimum duty and full-power starting kick; command power is not measured speed
  or stopping distance. The independent safety monitor, directional cliff
  interlocks, motor inhibition and watchdogs remain authoritative.
- Master off, snooze, pause and safety faults cancel pending approach. Snooze or
  a double tap during focus suspends the feature for five minutes. Robot Park
  also snoozes it. Enabled/approach preferences persist in SQLite; transient
  evidence, cooldown, counts and snooze do not survive a process restart.
- Legacy face visibility reminders are suspended while phone coaching is enabled,
  so looking down to write does not by itself cause a reminder. The feature uses
  the existing local vision worker and does not expose a browser camera stream.

Implementation: `deskbuddy/hardware.py` (classes/association),
`camera.py` (observations), `phone_coach.py` (decisions/movement), `main.py`
(timer/safety/audio integration), `web_app.py` and `web/` (controls/persistence).
Tunables in `deskbuddy/config.py` may be overridden in the robot JSON:
`phone_score`, `phone_grace_seconds`, `phone_min_frames`,
`phone_cooldown_seconds`, `phone_approach_seconds` (at most three seconds).

## Validate the baseline on the assembled robot

First stop the normal controller so the diagnostic can own the camera. Run on
the Pi, from the repository root:

```sh
python3 scripts/check_phone_coach.py --config config.deskbuddy.json --duration 60 --window
```

This initializes the production camera and detector, with **no GPIO, motor or
speaker initialization**. It draws person/phone boxes locally and prints state,
confidence, frame counts and `WOULD MEOW`. Omit `--window` over SSH; optionally use
`--output /tmp/phone-check.jpg` to inspect the last annotated frame. A saved photo
can be checked once with `--image /path/to/photo.jpg --output /tmp/result.jpg`;
a still image does not validate temporal recognition or camera throughput.

1. Use the final camera position, ordinary desk lighting, one person and visible
   upper body/hands. Confirm the person box is steady while typing or writing.
2. Hold/use a clearly visible phone near your body for longer than 12 seconds.
   Confirm associated detections and `WOULD MEOW`. If it keeps resetting, inspect
   framing, lighting, confidence and inference latency before tuning thresholds.
   A small, occluded or edge-on phone may be missed. Record actual outcomes.
3. Put the phone away. Writing/typing or looking down alone should not trigger
   it. A phone lying visibly within the person's box can still cause a reminder.
4. Restart the normal controller with `scripts/start_deskbuddy.sh`. In Settings
   enable phone reminders, initially leave approach off, and test a focus session
   longer than the grace period. Verify the actual meow and event; pause, disable,
   snooze, end focus and enter a break to confirm responses stop.
5. Verify bounded facing with a visible person left/right, then target loss.
   First test wheel output with the chassis supported. Test approach separately
   only after checking actual cliff placement, turn direction, sonar coverage,
   kick-start behavior, clearances and stop distance. Confirm camera loss, range
   loss and each cliff sensor stop motion; normal movement must never be used
   as evidence that physical stopping margins are already verified.

Local simulation can test the response path: run `python web_app.py --demo --sound`,
center the simulated person in Robot, click **Reset safety** after healthy readings
settle, enable the feature in Settings, start focus,
and toggle **Phone visible / hidden** in Robot → Simulation controls. Demo uses a
three-second grace period. This verifies logic/UI, not object recognition. A test
beep/tone is used with the default simulation audio backend.

## Report scope and future work

Describe this as an **optional sustained phone-detection focus reminder with
bounded facing and optional check-in movement**. Automated tests cover class
decoding, association, temporal thresholds/cooldown, controls/persistence, focus
integration and motor safety gates. They do not measure real phone accuracy.

Future evaluation should use labelled trials with phones at different angles,
calculators, notebooks, pens, laptops and legitimate study-related phone use,
across lighting, users, distances and camera placements. Measure false alarms,
missed detections, time to reminder and Pi inference latency. The bundled model
has a phone class but no dedicated calculator class. Additional training or
user-confirmed labels may be needed. Identity tracking, reacquisition outside
the view and distinguishing productive phone use are not implemented.
