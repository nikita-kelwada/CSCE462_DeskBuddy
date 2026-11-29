# Purpose: a mobile productivity helper robot

The product is a physical desk companion for CSCE 462. The app is its remote
control and setup interface. Keep the robot, its personality, its camera, and its
sensors at the center of future work.

Core capabilities:

- Watch for presence and sustained loss of a visible face during a focus session,
  then offer a gentle reminder. Describe this honestly as a computer-vision cue;
  face presence does not establish concentration, identity, or gaze.
- Keep Pomodoro focus/break time, signal transitions, and encourage breaks.
- Drive from the app in both simulation and commissioned hardware mode. Use short,
  renewable commands, stop on release/disconnection, and retain all sensor interlocks.
- Read range and cliff sensors, with directional protection for the current robot
  and optional digital obstacle inputs. Retain safety interlocks and explicit reset
  after an operator emergency stop.
- Follow/face a person when enabled, greet arrivals, respond to taps, rest, celebrate
  completed sessions, and offer optional water and stretch reminders.

Task lists and statistics are secondary conveniences. Do not turn the project
into a generic productivity/task-management app.

Hardware model, GPIO assignments, signal polarity, sensor footprint, rear coverage,
and stopping margins must be verified from the real robot. Do not guess wiring.
Mock mode is the default. Record physical test results separately from software
checks; the code/configuration alone does not establish electrical measurements.

The robot is physically large. Keep it parked during work, with bounded turns
for arrival/check-ins/breaks and operator-controlled positioning. Automatic desk
roaming, unmeasured turn angles, and return-to-home navigation are outside the
implemented scope. The software handoff is documented in SOFTWARE_STATUS.md;
software completion alone must not be represented as 80% assembled-project completion.
