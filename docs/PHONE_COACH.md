# Optional phone-use check-ins

This feature is a prototype phone-presence reminder during focus. It cannot infer
whether a person is studying or whether their phone use is useful. A visible
phone can be a calculator, reference or study tool. No-phone detection is not
proof of attention. No claim of measured recognition accuracy is made.

## Implemented behavior

- **Settings → Phone-use reminders** enables the feature; default is off.
  It runs only during an unpaused Focus phase. Breaks, idle, sleep and pause
  suspend it and clear pending motion/evidence.
- The current Pi profile uses `vision_backend: "person"` and `phone_backend: "emrecan"`.
  NanoDet supplies people; Emrecan's YOLO11m supplies the single `phone_usage` class.
  Phone inference uses local ONNX weights and its own worker, leaving person tracking
  independent. Legacy `phone_backend: "nanodet"` retains COCO class 67 and the optional
  person-area crop. No external inference service is used. The HOG/YuNet-only backend does not assess
  phone presence and reports unknown.
- Assessment needs exactly one fresh body detection of sufficient apparent size.
  A phone's center must fall inside the person's box, expanded 15% horizontally,
  5% above and 10% below. This is spatial association, not hand/identity tracking.
  Multiple people, face-only fallback, held boxes and lost/stale targets produce
  unknown and no reminder. The largest visible person is used for steering;
  phone coaching parks when phone assessment is ambiguous.
- At the default threshold, phone confidence must exceed **0.55**, with at least
  **four distinct positive phone observations spanning 8 seconds**. The robot profile
  uses threshold 0.45. Off-center detections count, and brief gaps of up to 6 s in
  the Emrecan profile (1.5 s in legacy defaults)
  preserve evidence without counting as positive frames. Control-loop ticks
  cannot count the same camera frame repeatedly. Assessment waits 0.8 seconds
  after motor output; movement and unknown frames cannot establish phone absence.
- **The robot profile (`config.deskbuddy.json`) now uses Emrecan, `phone_score` 0.45 and
  `phone_grace_seconds` 8.** Older NanoDet measurements on the robot 2026-11-29, with the camera at
  table height: a phone held up at chest height scored 0.20-0.44 (never 0.55);
  with no phone in view the score never exceeded 0.12. At 0.25 the longest
  unbroken run was 9.4 s, so 12 s never triggered. `--demo` overrides the grace to 3 s.
  These older scores do not calibrate Emrecan. Its separate observations expire
  after `phone_timeout` (8 s); cached results count once. Four distinct positives
  and actual inference latency may make the first cue take longer than 8 seconds.
  Brief person-detector misses or ambiguous frames mask phone assessment but do not
  cancel an inference already running. Its source timestamp remains independent of
  newer person frames, including missed-person frames. Stopping a focus scan or
  moving still discards pending phone results. Diagnostics distinguish paused,
  processing, ambiguous/no-person, expired, failed, and ready phone observations.
- The first qualifying detection sends a notice and `phone_reminder` hiss while
  staying parked. If positive detection continues, a second reminder is eligible
  **15 seconds later**. After that follow-up, reminders are quiet for **10 seconds**;
  camera assessment continues throughout. If the phone remains visible, another
  cue cycle can start after that quiet period. The focus timer keeps running.
- Five seconds of distinct, clear person-visible frames with no phone ends the
  episode. A later pickup needs another eight seconds of evidence and can trigger
  a new cue before the previous episode's quiet deadline. Camera loss, uncertain
  scores and held boxes are unknown, not evidence the phone was put away.
- **Approach on check-in** is a separate default-off preference. Only the follow-up
  can request an approach, at most once per continuous episode. The main controller
  hands that request to the existing follower for facing and approaching. There
  are no idle phone-centering turns to interrupt observation. The robot stays by
  the user for up to eight seconds after arriving, then backs away. Confirmed
  phone absence or acknowledgement interrupts an ongoing approach and returns it
  immediately. A front edge cancels the check-in without an automatic return.
- Actual motion uses the follower's configured speed and the existing driver
  trims, minimum duty and starting kick. Command power is not measured speed or
  stopping distance. Independent safety monitoring, cliff interlocks, motor
  inhibition and watchdogs remain authoritative.
- Double tap during focus acknowledges the cue and allows **20 seconds** to
  respond while observation continues. It interrupts the approach immediately.
  Explicit **Snooze 5 min** and Robot Park still silence reminders for five minutes.
  Master off, pause, break and safety faults reset the reminder sequence.
  Enabled/approach preferences persist in SQLite; transient episode state does not.
- Enable robot audio (`--sound`, as in the Pi launcher), unmute it and verify the
  speaker. Browser chimes are separate from the robot hiss. No focus score or
  penalty is inferred from phone detection.
- Legacy face visibility reminders are suspended while phone coaching is enabled,
  so looking down to write does not by itself cause a reminder. The feature uses
  the existing local vision worker and does not expose a browser camera stream.

Implementation: `deskbuddy/hardware.py` (classes/association),
`camera.py` (observations), `phone_coach.py` (decisions/movement), `main.py`
(timer/safety/audio integration), `web_app.py` and `web/` (controls/persistence).
Tunables in `deskbuddy/config.py` may be overridden in the robot JSON:
`phone_backend`, `phone_model`, `phone_timeout`, `phone_score`, `phone_grace_seconds`, `phone_min_frames`,
`phone_miss_grace_seconds`, `phone_followup_seconds`, `phone_clear_seconds`,
`phone_ack_seconds`, `phone_cooldown_seconds`, `phone_approach_seconds` (request lifetime).

## Validate the baseline on the assembled robot

First stop the normal controller so the diagnostic can own the camera. Run on
the Pi, from the repository root:

```sh
python3 scripts/check_phone_coach.py --config config.deskbuddy.json --duration 60 --window
```

This initializes the production camera and detector, with **no GPIO, motor or
speaker initialization**. It draws person/phone boxes locally and prints state,
confidence, frame counts and `WOULD HISS`. Omit `--window` over SSH; optionally use
`--output /tmp/phone-check.jpg` to inspect the last annotated frame. A saved photo
can be checked once with `--image /path/to/photo.jpg --output /tmp/result.jpg`;
a still image does not validate temporal recognition or camera throughput.

1. Use the final camera position, ordinary desk lighting, one person and visible
   upper body/hands. Confirm the person box is steady while typing or writing.
2. Hold/use a clearly visible phone near your body for longer than 8 seconds.
   Confirm the first `WOULD HISS`, a follow-up 15 seconds later, then 60 seconds
   without reminders while positive frames keep arriving. If evidence resets, inspect
   framing, lighting, confidence and inference latency before tuning thresholds.
   A small, occluded or edge-on phone may be missed. Record actual outcomes.
3. Put the phone away. Writing/typing or looking down alone should not trigger
   it. A phone lying visibly within the person's box can still cause a reminder.
4. Restart the normal controller with `scripts/start_deskbuddy.sh`. In Settings
   enable phone reminders, initially leave approach off, and test a focus session
   longer than the grace period. Verify the actual hiss and event; pause, disable,
   snooze, end focus and enter a break to confirm responses stop.
5. Verify that the first cue remains parked even for an off-center person.
   Check a follow-up approach with a visible person left/right, then target loss.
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
