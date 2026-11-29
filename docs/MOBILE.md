# Phone access

The web UI has **Focus**, **Robot** and **Settings** tabs, with a persistent Stop
button. Hold a direction to drive; release, cancellation, a view change or lost
focus stops it. Commands also expire without renewal if Wi-Fi drops. Pairing does
not arm motors or clear an operator stop.

## Connect

1. Put the phone and Pi/controller on the same trusted Wi-Fi, or connect the Pi
   to the phone's hotspot.
2. On the Pi run `scripts/start_deskbuddy.sh`. It includes `--host lan`, which
   accepts the controller's current local-network address. For a simulated test,
   use `python web_app.py --demo --host lan` instead.
3. Open the printed `http://<pi-address>:8000` URL on the phone.
4. Enter the six-digit pairing code from the terminal or bottom of the robot's
   screen. On the physical robot, four taps show the address/code again.
5. Use Robot for driving and Focus for study plans. Inspect the robot/surface
   and follow the displayed safety status before requesting movement.

Default localhost access works only on the computer running the controller and
does not require phone pairing. `--host` also accepts a specific private IPv4
address. A `localhost` URL on a phone points to the phone, not the Pi.

## Pairing and storage

Normal operation stores paired-phone sessions in the controller's SQLite database
for up to 30 days, across restarts. The six-digit code can change when the server
restarts without invalidating existing stored sessions. Demo mode uses an in-memory
database, so its data and pairings disappear on restart.

API state and control requests over Wi-Fi require pairing. Write requests retain
control-token and Host/Origin checks; pairing attempts are rate limited. Camera
images are not exposed by the browser API. The system uses local HTTP on a trusted
network; it is not an internet-hosted service.

If campus or guest Wi-Fi isolates devices, use a network that permits peer
connections, such as the phone hotspot. With `--host lan`, check the newly printed
address after changing networks. The controller/display keep running without an
open browser; a laptop is not required to host the app when it runs on the Pi.

## Verification

`tests/test_phone_access.py` covers pairing, persistence, expiry, request checks and
spoofed localhost headers. `scripts/check_robot_ui.mjs` exercises mouse/keyboard/
touch driving, stop-on-navigation and 320/390/768px layouts. It refuses physical
hardware mode and leaves simulated motors stopped. These checks do not substitute
for a physical phone/browser or robot test.

The browser check accepts `ROBOT_URL` and `ROBOT_PAIR_CODE` for a Wi-Fi test. Keep
pairing codes out of saved files. See [setup](SETUP_STEPS.md) for real-robot use.
