# Example profiles

Use the root `config.deskbuddy.json` for the current robot: four individual cliff
inputs, L298N PWM-input driver, HC-SR04, Camera Module 3 and MPU6050 taps.

- `unconfigured.json`: starting template for a different robot. Hardware mode
  refuses it until real motor/sensor assignments and verification are supplied.
- `shared-cliffs.json`: older two-line cliff adapter example and regression-test
  fixture. It is **not the current wiring**. Its false verification flags deliberately
  prevent motor arming. Each member of a shared pair must independently signal an
  edge before a shared input can be considered usable.

Copy an example to root `config.local.json` for local changes; that file is ignored
by Git. Do not replace the current robot profile with the shared-line example.
