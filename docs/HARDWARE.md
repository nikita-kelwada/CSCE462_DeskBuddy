# Raspberry Pi 3B+ hardware test setup

The supplied parts list selects an L298N driver, TCRT5000/LM393 digital cliff
modules, HC-SR04 ultrasonic range sensor, Camera Module 3, and an MPU6050 intended
for tap detection. No physical hardware has been tested.

Copy `config.pi3b-l298n.example.json` to `config.local.json` after resolving the
items below. The example records known connections and deliberately cannot arm
motors. It preserves the requested shared cliff wiring as two grouped inputs;
false verification flags mean electrical behavior/coverage remain untested.
All pin numbers below use BCM numbering.

## Known connections and unresolved wiring

| Connection | BCM GPIO | Configuration |
| --- | --- | --- |
| L298N IN1 / IN2 | 5 / 6 | `left_pins` (channel A; verify actual wheel side) |
| L298N IN3 / IN4 | 13 / 19 | `right_pins` (channel B; verify actual wheel side) |
| L298N ENA and ENB together | 25 | `motor_enable_pin`; `l298n_shared_enable` adapter |
| Both front cliff D0 outputs | 26 shared | `front_pair`: one combined input |
| Both rear cliff D0 outputs | 21 shared | `rear_pair`: one combined input |
| HC-SR04 Trig | 16 | `ultrasonic_trigger_pin` |
| HC-SR04 Echo | 20 through voltage reduction | `ultrasonic_echo_pin` |
| Camera Module 3 | CSI camera connector | `camera_backend: "picamera2"` |
| Separate forward-facing IR obstacle modules | Not supplied | Leave `ir_pins` empty until wired |
| MPU6050 | Wiring not supplied | Disabled; current digital tap adapter does not implement MPU6050 |
| Speaker | Connection not supplied | Uses Pi OS selected audio output with `--sound` |

The software supports the requested shared wiring: each group is one GPIO device,
with no left/right distinction. Either group's cliff signal stops all movement.
It cannot determine which physical member triggered a group.

The LM393 comparator has an open-collector output, which can support a shared
line with suitable circuitry. This does not establish the output polarity or
pull-up voltage of a complete third-party module. If each module pulls LOW on
cliff, either can pull a shared line LOW. If each pulls LOW on safe surface,
the member still over the desk can mask the member over an edge; merely inverting
the GPIO interpretation in software cannot recover that hidden signal.
See [TI's LM393 specification](https://www.ti.com/product/LM393).

Keep the physical wiring as supplied while testing its combined behavior. Motor
operation requires `cliff_shared_verified: true`, set only after the following
test passes for each member. If it fails, direct shared D0 wiring cannot provide
the required independent edge protection; a polarity/combining circuit change
or individual inputs would be necessary. The software cannot fix electrical masking.

### Check the shared lines without motors or the range sensor

First verify the D0 line voltages are Pi-compatible. Disconnect motor power and
support the robot. Run from the repository root:

```sh
python scripts/read_cliffs.py --hardware --config config.pi3b-l298n.example.json --duration 60
```

This initializes ONLY GPIO26 and GPIO21 as inputs. It does not touch the motor,
enable, ultrasonic, or camera pins and does not require the Echo verification flag.
It prints `raw_gpio` levels and `interpreted_cliff` flags. Determine actual polarity
from raw levels before relying on the interpreted values, then repeat with an
edited local configuration. There must be a distinct, consistent cliff level for
all three edge cases within each pair:

| Physical condition for a pair | Required combined interpretation |
| --- | --- |
| Both sensors over the desk | Safe |
| Left sensor over an edge, right over the desk | Cliff |
| Right sensor over an edge, left over the desk | Cliff |
| Both sensors over an edge | Cliff |

Repeat for the front and rear pairs. Support/withdraw a test surface under each
sensor rather than allowing the robot to fall. Do not set `cliff_shared_verified`
if only the both-over-edge test works. This diagnostic does not automatically
certify the wiring or change verification flags.

The MPU6050 is an I2C accelerometer/gyroscope. Detecting a tap requires an I2C
adapter and calibrated acceleration logic, rather than assigning `tap_pin` to
SDA/SCL or treating it as a digital vibration switch. It is not implemented yet;
leave `tap_pin` null. Send the module wiring before adding this optional feature.

## Electrical checks before power

- Power down before changing connections. Provide a common logic ground between
  Pi, driver, and sensors; power the motors from a suitable motor supply.
- Standard HC-SR04 Echo is a 5 V signal. Use a suitable divider/level shifter
  between Echo and GPIO20. GPIO Zero documents an example using 330 ohms from Echo
  to the GPIO junction and 470 ohms from the junction to ground (about 2.94 V at
  5 V input). Confirm the actual circuit before setting
  `ultrasonic_echo_protected` true. Do not connect raw Echo to a Pi input.
- Remove the L298N **ENA and ENB enable jumpers** before connecting their enable
  inputs to GPIO25. Do not confuse these with a board's separate 5 V regulator
  jumper, which depends on the board and motor supply. Verify the board schematic.
  The software uses one shared enable device, disables it for stop/fault/shutdown,
  and varies wheel power using PWM on the direction inputs. Independent wheel
  speed remains available even though ENA and ENB share one gate. Add an external
  pull-down/interlock if needed to keep enable low during boot/process failure.
- Verify each TCRT module's D0 output/pull-up voltage is Pi-compatible. A module
  powered from 5 V may have a 5 V pull-up; an LM393 label alone does not establish
  that the complete board output is safe for a Pi. Use compatible supply/level
  conversion as required by the actual board. Leave A0 unconnected for this
  digital adapter.

References: [GPIO Zero HC-SR04 wiring](https://gpiozero.readthedocs.io/en/stable/api_input.html#distancesensor-hc-sr04),
[Raspberry Pi GPIO electrical guidance](https://www.raspberrypi.com/documentation/computers/raspberry-pi.html#gpio-pins),
[ST L298 datasheet](https://www.st.com/resource/en/datasheet/l298.pdf),
[HC-SR04 module specification](https://cdn.sparkfun.com/datasheets/Sensors/Proximity/HCSR04.pdf),
[MPU6050 manufacturer specification](https://dlnmh9ip6v2uc.cloudfront.net/datasheets/Sensors/IMU/PS-MPU-6000A-00v2-2.pdf).
The IC datasheets do not specify every third-party breakout board's wiring.

## Install and test in order

From the repository folder on a Pi desktop with Python 3.10 or newer:

```sh
sudo apt update
sudo apt install python3-venv python3-pygame python3-opencv python3-gpiozero python3-picamera2
python3 -m venv --system-site-packages .venv
source .venv/bin/activate
```

No Adafruit ToF package is needed for HC-SR04; this adapter uses GPIO Zero. Do not
install another OpenCV pip distribution over the OS-provided OpenCV unnecessarily.

### 1. Camera and speaker, with simulated wheels/sensors

The supplied profile can select the camera while shared cliff behavior is unverified:

```sh
python web_app.py --live-camera --config config.pi3b-l298n.example.json --sound
```

Open `http://localhost:8000/?view=hardware`. The simplified layout shows the real
camera and real local speaker controls; the mode badge correctly says SIMULATION
because wheels and range/cliff inputs are mock. Enter/leave the camera view to
check the person indicator. Change **Volume**, release the slider to save, then
click **Test beep on robot**. Audio comes from the Pi OS selected output. No
animated character window opens. Stop with Ctrl+C before starting another process.

For a camera-only terminal check:

```sh
python scripts/run_camera.py --hardware --config config.pi3b-l298n.example.json --duration 20 --output /tmp/camera.jpg
```

Expect `valid=True`, detection changes, and horizontal values negative left,
positive right. Open `/tmp/camera.jpg` to inspect a frame. This is a lightweight
body/face detector, not identity recognition or a guarantee of detecting every pose.

### 2. Range and cliff inputs, without any motor GPIO access

After checking the shared cliff lines and verifying Echo protection,
copy/edit the profile. Leave `footprint_verified` and `rear_verified` false:

```sh
python scripts/run_sensors.py --hardware --config config.local.json --duration 60
```

This read-only check no longer requires a motor configuration or footprint claim.
It prints range in metres, raw cliff GPIO levels (0/1), interpreted cliff flags,
and any configured forward IR obstacle flags. Move a flat object in front of the
HC-SR04; values should change. A missing, stuck, too-short, out-of-range, or timed
out echo returns invalid, never a retained previous good value.

Move a piece of the actual desk surface under/away from each downward sensor,
with the robot supported and motor power disconnected. Each sensor must report
`False` on a supported surface and `True` when the surface is absent. Adjust the
module potentiometers/mounting and software polarity from measurements:

- `cliff_pull_up: true` gives GPIO Zero a logical active value when raw GPIO is LOW.
- With that pull-up, set `cliff_active_state: false` if **HIGH means cliff**;
  use `true` if **LOW means cliff**.
- All cliff sensors currently share these settings; mixed polarities require an
  adapter change. The example's polarity is unverified and must be measured.

Only claim `footprint_verified: true` after checking placement over the swept
wheel footprint and adequate stopping margins. Set `rear_verified: true` only
after separately verifying rear protection; otherwise reverse remains blocked.

### 3. Integrated controls with real wheels lifted

After the previous checks, run:

```sh
python scripts/check_setup.py --hardware --config config.local.json --sound
python web_app.py --hardware --config config.local.json --sound
```

The preflight checks files/configuration/packages, not physical operation. Separate
forward IR sensors are optional; an empty `ir_pins` mapping reports no separate IR
obstacle protection. It does not disable configured TCRT cliff inputs.

Open `http://localhost:8000`. Hardware mode shows the simplified panel. Confirm
healthy readings, explicitly reset safety, then briefly hold forward/reverse.
Release to stop; check wheel direction, power adjustment, and every cliff/fault
input. If necessary adjust channel-side mapping and inversion with power removed.
No following or automatic facing is enabled by this profile. Only one controller
may own the robot. Keep an accessible motor-power cutoff.

The ultrasonic adapter allows at least 60 ms between triggers and uses bounded
edge capture in a separate range worker. Its nominal sound speed is 343 m/s;
temperature, target geometry, electrical noise and Linux GPIO timing affect
accuracy. Verify actual readings and safety margins on the Pi under camera load.
