# Current Deskbuddy hardware

The final robot uses a Raspberry Pi 3B+, L298N driver, four individual digital
TCRT5000/LM393 cliff sensors, HC-SR04, MPU6050, Camera Module 3, speaker and a
front-facing HDMI display. No acrylic reflector is part of this design.

The authoritative software profile is `../config.deskbuddy.json`, loaded by
`../scripts/start_deskbuddy.sh`. Drivers live in `../deskbuddy/hardware.py` and
`../deskbuddy/sensors.py`. Configuration establishes software assignments, not a
measurement or physical inspection of every wire.

## Current GPIO assignments

All GPIO numbers in code use BCM numbering. Physical pins refer to the Pi's 40-pin header.

| Component signal | BCM GPIO | Physical pin | Implementation |
|---|---:|---:|---|
| L298N IN1, left forward input | 5 | 29 | `left_pins[0]` |
| L298N IN2, left reverse input | 6 | 31 | `left_pins[1]` |
| L298N IN3, right forward input | 13 | 33 | `right_pins[0]` |
| L298N IN4, right reverse input | 19 | 35 | `right_pins[1]` |
| L298N ENA + ENB shared | 25 | 22 | `motor_enable_pin` |
| Front-left cliff D0 | 26 | 37 | `cliff_pins.front_left` |
| Front-right cliff D0 | 23 | 16 | `cliff_pins.front_right` |
| Rear-left cliff D0 | 21 | 40 | `cliff_pins.rear_left` |
| Rear-right cliff D0 | 12 | 32 | `cliff_pins.rear_right` |
| HC-SR04 Trig | 16 | 36 | `ultrasonic_trigger_pin` |
| HC-SR04 Echo, after voltage reduction | 20 | 38 | `ultrasonic_echo_pin` |
| MPU6050 SDA, usual I2C bus 1 mapping | 2 | 3 | `SMBus(1)`; header routing inferred from the bus |
| MPU6050 SCL, usual I2C bus 1 mapping | 3 | 5 | `SMBus(1)`; header routing inferred from the bus |

The old shared-cliff arrangement is retained only as an alternative-adapter test
fixture under `../config/examples/shared-cliffs.json`. It is not the final wiring.

## Motors and cliff inputs

`TrimmedL298NDriver` creates one shared PWM-capable enable at 1000 Hz and the four
direction outputs at 500 Hz. Normal movement holds enable high and applies power
per wheel on the direction inputs. A stop brakes briefly with both inputs high,
then drops outputs to coast. Actual output-terminal labels, motor lead polarity,
board regulator wiring and power-source connections must be checked on the robot.
Driver comments describe a 5 V motor supply; they do not identify its source.

Remove ENA/ENB enable jumpers before externally driving their shared enable net.
The separate regulator jumper depends on the exact L298N breakout and supply;
its actual position is not documented. All logic must share a ground reference.

The current profile uses `cliff_pull_up: false` and `cliff_active_state: true`:
GPIO inputs have pull-downs and HIGH means edge. Confirm that every physical module
matches this polarity and supplies a Pi-compatible output. Module VCC wiring and
any external D0 level protection are not documented. A0 is not used by the software.
Directional protection blocks movement toward a triggered edge. Both front and rear
edges stop motion. Operator emergency stop remains latched until reset.

## Range sensor and IMU

The current HC-SR04 adapter is `GpiozeroRange`. Both the driver and the retained
hardware diagnostic describe a **1 kOhm / 2 kOhm Echo divider**. The repository does
not show the installed resistor order or breadboard junction. Verify the actual
circuit: a standard 5 V Echo must not connect directly to a Pi GPIO input.
`ultrasonic_echo_protected: true` records configuration intent; it is not a voltage reading.

The MPU6050 tap detector is implemented in `MPUTapSource` / `TapDetector`, using
`smbus2`, I2C bus 1 and default address `0x68`. It polls acceleration; no INT GPIO
is assigned. Tap groups wake/react/acknowledge in the companion state machine.
IMU breakout VCC, ground pin selection, AD0 wiring and pull-up circuitry must be
recorded from the physical build; they cannot be inferred from the address alone.

## Camera, screen, speaker and power

- Camera Module 3 uses the CSI connector through Picamera2; no 40-pin GPIO is assigned.
- The final screen uses HDMI and faces the user directly. Its separate power source,
  rating and cable are not specified in the repository.
- Cat sounds select `plughw:CARD=Headphones,DEV=0`, the Pi's headphone audio output.
  Speaker/amplifier model, power and cable details are not recorded.
- Pi, driver and sensor logic require a common ground reference. Actual ground-header
  pins, breadboard rail bridges, power-bank ports, motor supply branching and module
  VCC rails must be traced on the assembled robot.
- Pi GPIO signals are 3.3 V logic. Do not apply 5 V or motor power to a GPIO input.

## Test the hardware independently

Stop the main controller first. Use only one owner of the GPIO/camera at a time.
Support the robot with wheels lifted for motor tests.

```sh
python3 scripts/hardware/diagnostics.py check
python3 scripts/hardware/diagnostics.py watch
python3 scripts/hardware/diagnostics.py imu
python3 scripts/hardware/diagnostics.py tap
python3 scripts/hardware/diagnostics.py steer
python3 scripts/read_cliffs.py --hardware --config config.deskbuddy.json --duration 60
python3 scripts/run_sensors.py --hardware --config config.deskbuddy.json --duration 60
```

`read_cliffs.py` opens only cliff inputs. Preflight checks configuration, files and
packages without accessing hardware:

```sh
python3 scripts/check_setup.py --hardware --config config.deskbuddy.json --display --sound
```

Software tests and configuration flags do not establish electrical compatibility,
actual turn angles, detection accuracy, motor current or stopping distance. Measure
those on the assembled robot before representing them as final-report results.
