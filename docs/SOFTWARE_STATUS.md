# Deskbuddy software status

The integrated controller is implemented in `deskbuddy/`; root launchers retain the
existing commands. Simulation is the default. The physical robot configuration is
`config.deskbuddy.json`; see [current hardware](HARDWARE.md) for assignments and
remaining physical documentation gaps.

Implemented and covered by automated checks:

- Focus/break cycles, cycle-count and whole-cycle time-goal planning, pause/resume/reset.
- SQLite tasks, sessions and preferences; paused recovery with the current cycle and frozen lengths.
- MPU6050 tap groups and wake/reaction/acknowledgment behavior.
- Camera person tracking, face-visibility cues, grace/cooldown/snooze for reminders.
- Manual drive leases, stale-command protection, phone pairing and persistent paired sessions.
- Directional cliff protection for the current robot, emergency stop and fault handling.
- Following, bounded facing, approach animation and break/session reactions.
- Spendable XP, idempotent focus/break/task rewards, abandonment penalties and permanent avatar unlocks.
- Responsive Shop and live avatar idle/approach/sitting selection; shared focus, break, waiting and celebration effects use the equipped cat. Box/sleep keep original artwork.
- A single controller owning hardware, local web API, cat display and sound.
- Read-only preflight and separately runnable component/hardware diagnostics.

The active cat sheets and two vision models each have one shared copy under
`assets/`. The unused Blender/Fluent/duplicate packs and obsolete conversion tool
are removed. `deploy/autostart/deskbuddy.desktop` is the optional desktop startup
entry; obsolete service templates are removed.

Run `python -m unittest discover -s tests` and the browser check described in
[README](../README.md). Tests use mock GPIO/motors and dummy SDL devices; they do
not establish physical wiring, braking distance, camera accuracy or battery runtime.
The retained hardware diagnostics are the source of the integrated driver tuning;
new physical performance claims still require measured evidence from the robot.

## Phone-use check-ins

The optional prototype now decodes COCO phone detections alongside people from
the shared NanoDet model, associates them spatially, and requires distinct fresh
frames over a grace period during focus. Settings provides master enable, approach
opt-in, snooze and status. Preferences persist in SQLite. Motor requests pass
through existing safety controls. This is phone presence detection, not proof of
inattention or unproductive work. Mounted-camera accuracy, calculator/notebook
confusion, Pi throughput and physical stopping margins still need testing; see
[the validation checklist](PHONE_COACH.md).

## XP and avatars

See [XP and avatars](XP_AVATARS.md) for the twelve-cat catalog, original asset
manifest, ledger/migration details and Raspberry Pi verification. Existing users
start with 0 XP and free Mochi; all eleven additional avatars cost 25 XP each.
