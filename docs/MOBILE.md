# Use your phone as the robot remote

The phone interface has Robot, Drive, Pomodoro and More views, large touch targets,
and a persistent Stop button. Hold a direction to drive; lift your finger, cancel
the touch, change views, or leave the app to stop. Manual commands also expire
without renewal if Wi-Fi drops. The safety latch and physical sensor checks remain
active. Pairing never arms the motors or clears a fault.

## Connect over local Wi-Fi

1. Put your phone and the computer/Pi running the robot on the same trusted Wi-Fi.
2. Find the computer/Pi's private IPv4 address in its Wi-Fi settings.
3. Bind the app to that specific address. For example, substituting your address:

   ```sh
   .venv/bin/python web_app.py --demo --host 192.168.1.42
   ```

4. Open the printed `http://192.168.1.42:8000` address in your phone's browser.
5. Enter the six-digit pairing code printed in the robot terminal.
6. Choose Drive. Inspect the surface and reset the safety latch before moving.

The default command still binds to localhost and is only accessible on the same
computer. `--host` accepts a specific private IPv4 address, not `0.0.0.0` or a
public address. The computer browser can use the same printed Wi-Fi address.

For actual configured hardware, replace `--demo` with
`--hardware --config config.local.json`; add `--display --sound` for its screen/audio.
Demo mode always uses simulated outputs and temporary data.

## Pairing and connection behavior

- Robot state, camera frames and controls require pairing over the Wi-Fi address.
- A successful pairing creates an HttpOnly, SameSite cookie lasting up to 12 hours.
  A server restart invalidates all phone sessions and generates a new code.
- Pair attempts are rate limited. Controls also require the per-process API token
  and matching Host/Origin. Loopback access remains available without phone pairing.
- This is local HTTP access for a trusted network, not an internet hosting feature.
  Do not forward the port publicly. The app does not provide TLS encryption.
- Changing Wi-Fi can change the host IP. Stop/restart with the new address and pair
  again. Approve the operating system's incoming-connection prompt if one appears.
- Some campus/guest networks isolate devices. If the URL cannot be reached from
  your phone, use a network that permits peer connections, such as a private router
  or a suitable hotspot. `localhost` on the phone refers to the phone itself.

## Verification

Python tests cover pairing, protected camera/state/commands, request origins,
rate limiting, expired sessions and spoofed localhost headers. The Chrome check
uses actual emulated touch press/release/cancellation and verifies that switching
mobile views stops driving. It checks 320, 390 and 768px widths plus desktop layout.
These are browser-emulation checks, not a physical iPhone/Safari validation.

The optional browser check accepts `ROBOT_URL` for a Wi-Fi URL and
`ROBOT_PAIR_CODE` for the current terminal code; keep the code out of saved files.
It requires a simulated, idle robot and leaves it emergency-stopped after testing.
