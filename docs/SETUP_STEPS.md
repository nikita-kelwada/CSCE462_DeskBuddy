# DeskBuddy: setup and testing, step by step

## 0. How it fits together

| Device | Job |
|---|---|
| **Raspberry Pi (the robot)** | Runs everything: the cat on its screen, sensors, camera, motors, sound, and the web app. **All commands below run on the Pi.** |
| **Your laptop** | Optional. A VS Code terminal connected to the Pi over SSH counts as "on the Pi". |
| **Your phone** | Just opens the web app link in its browser and controls the robot. Nothing is installed on it. |

Every command starts in the project folder on the Pi:

```sh
cd ~/462/CSCE462_Project
```

The three ways to start it (pick one, never two at the same time):

| Command | What is real |
|---|---|
| `python3 web_app.py --demo --display --sound --host lan` | **Nothing.** Simulation with fake sensors and short timers. The robot will not react, only the cat on the screen and the phone app. |
| `python3 web_app.py --live-camera --config config.deskbuddy.json --display --sound --host lan` | Camera only. Wheels and sensors are simulated, so it can't move. |
| `scripts/start_deskbuddy.sh` | **Everything**: motors, cliff sensors, distance sensor, taps, camera, cat sounds. |

* `--display` shows the cat **fullscreen** on the Pi's screen (**Esc** on the Pi closes it; the
  **Open LED screen** button in the app opens it again; add `--windowed` for a normal window).
* `--host lan` lets your phone connect. Without it only the Pi's own browser can open the app.
* It keeps running while the terminal stays open. **Ctrl+C** in that terminal stops it.
  (Once autostart is set up in step 6 you don't need a terminal at all.)

### Opening the app on your phone

1. Phone on the **same Wi-Fi** as the Pi (or the Pi on your phone's hotspot, see step 6).
2. Open **`http://<pi-address>:8000`** in the phone browser. It must start with `http://`, not `https://`.
   * The address is printed in the terminal and shown at the bottom of the robot screen for
     3 minutes after starting. **Tap the robot 4 times** to show it again (real robot only).
   * At home it is currently **http://10.218.5.168:8000**. **http://raspberrypi.local:8000** also
     works on most phones.
3. Type the **6-digit pairing code** (terminal / bottom of the robot screen). The phone stays
   paired for 30 days, even after restarts. Tip: add the page to your home screen.

On the Pi itself you can always use **http://localhost:8000** in Chromium (no code needed).

---

## 1. One-time: screen orientation

The robot screen (DSI, 720×1280) is portrait by default. It has been set to landscape and
saved in `~/.config/kanshi/config` (`transform 90`). If it is upside down, change it to 270:

```sh
WAYLAND_DISPLAY=wayland-0 wlr-randr --output DSI-1 --transform 270     # now
sed -i 's/transform 90/transform 270/' ~/.config/kanshi/config          # after reboots
```

This rotates the desktop. Mirroring/flipping the **cat** for the acrylic is done in the app instead
(step 5).

---

## 2. Simulation (no robot needed)

```sh
python3 web_app.py --demo --display --sound --host lan
```

Open the app on your phone (above). Short timers: focus = 20 s, break = 5 s.

### The app

| Tab | What is there |
|---|---|
| **Desk** | Focus timer (25/45/60 min or **Custom** for any 1–120 min, **Start focus**, **Reset**, **Got it, taking a break**), tasks, recent sessions, **Open LED screen** |
| **Robot** | **Stop robot**, **Reset safety**, arrow pad (hold to drive), wheel power, **Face person**, **Park**, **Follow person**, sensor readings, **Simulation controls** (tap to expand), **Robot activity** log |
| **Settings** | Volume, LED screen (mirror / rotate for the acrylic), presence reminders, automatic facing |

**Robot activity** (Robot tab) shows what the robot decided and why. Keep an eye on it.

### Test every use case

Expand **Robot → Simulation controls**; most steps use those buttons. Watch the cat on the Pi.

| # | Use case | Do this | You should see |
|---|---|---|---|
| 1 | **Presence detection** | **Person present / absent** (person leaves), wait ~20 s | "waiting..." bubble and a floating "?" |
| 2 | **Greeting** | Press **Person present / absent** again (person returns) | Cat hops, "Welcome back!", sparkles, trill sound |
| 3 | **Idle / sleep** | Person absent, don't touch anything for ~60 s | Sleeping cat with Z's. **Person present** wakes it with a greeting |
| 4 | **Tap** | **Tap input**, **Double tap**, **Triple tap** | 1 = hearts (happy), 2 = stars (excited), 3 = hearts + purr. Tap while asleep = "!" (surprised) and it wakes up |
| 5 | **Focus companion** | Desk → **Start focus** | Cat reads a book (pages turn), countdown top-right |
| 6 | **Session completion** | Wait for the 20 s focus to end | Confetti, stars, "Session complete!" |
| 7 | **Break reminder** | Right after the celebration | "Break time!", blinking "!", repeating mew, **Got it, taking a break** appears on the Desk tab. Press it (or **Double tap**): reminder stops, "Stretch & rest your eyes" |
| 8 | **Focus check-in** | Start focus, press **Face signal on / off** (face hidden), wait ~3 s | "Still there?" + activity log entry. **Double tap** during focus snoozes check-ins for 5 min |

### Movement and safety (simulated wheels)

1. Robot tab → **Reset safety** (in simulation the wheels start locked).
2. Hold an arrow: the wheel numbers in **Sensor readings** change; release and they go to 0.
3. **Follow person**, then **Person left / centered / right** and **Near / Far object**: the wheels
   curve toward the person and stop when near.
4. **Toggle cliff**: wheels stop and the reason shows. Toggle it back, **Reset safety**.
5. **Stop robot** (top) is the emergency stop; it always needs **Reset safety** afterwards.

If all of this works, the software is fine. **Ctrl+C** to stop.

---

## 3. Real camera, fake wheels

```sh
python3 web_app.py --live-camera --config config.deskbuddy.json --display --sound --host lan
```

Nothing else may be using the camera (old `test_ev.py`, `rpicam-hello`, a second copy of the app).

* Sit in front of the robot: **Sensor readings → person** turns on within a second or two and the
  cat greets you.
* Walk away ~20 s: "waiting...". Come back: "Welcome back!".
* Start a focus session and turn away for a while: you get a check-in.
* Taps still come from the simulation buttons here (the tap sensor is only read in full mode).

---

## 4. Hardware checks with the old test script

Wheels **off the desk** (robot on a box) for the motor tests. This is last week's tested code,
so it tells you whether the wiring is still fine. Stop DeskBuddy first (Ctrl+C, or
`pkill -f web_app.py` if it autostarted).

```sh
cd testing_Nov_23rd
python3 test_ev.py check       # one-shot PASS/FAIL: sensors, IMU, camera, power
python3 test_ev.py watch       # live cliff + distance values (Ctrl+C to stop)
python3 test_ev.py tap         # 2 taps = meow, 3 = purr
python3 test_ev.py steer       # robot ON the desk, small turns: prints TURN_INVERT = True/False
cd ..
```

* In `watch`, all four cliff sensors should say *table* on the desk. (The first integration check
  showed **front_right** as *edge*: check its height and angle.)
* Put the `steer` result in `config.deskbuddy.json`: `"turn_invert": true` or `false`.
* Drifts when driving straight: adjust `"right_trim"` / `"left_trim"` (`test_ev.py straight` helps).

---

## 5. Full robot

Robot in the middle of the desk, hand ready for the first run.

```sh
scripts/start_deskbuddy.sh
```

Connect your phone (section 0), then in order:

1. **Sensors**: Robot tab → **Sensor readings**: four cliff sensors *clear*, a distance value,
   person on/off as you move. The wheels arm by themselves after ~0.5 s of good readings.
2. **Taps**: tap the robot 1 / 2 / 3 times: hearts / stars / purr. 4 taps: phone address on screen.
3. **Manual drive**: low wheel power, short presses. Forward must be forward, left must be left
   (a backwards side: `invert_left` / `invert_right` in the config).
4. **Edge test**: drive slowly toward the edge. It brakes at the edge and won't go further forward,
   but reversing still works. Same for the back.
5. **Follow**: **Follow person**. It searches in small turns, curves toward you, stops ~25 cm
   away, and turns to face you if you move sideways.
6. **Full session**: Desk → **Custom** → 1 → **Set** for a quick test →
   **Start focus**. It stays parked during focus, celebrates, then reminds you to take a break
   until you double tap. With **Follow person** on it also wiggles and drives over to you.
7. **Hologram**: look at the cat through the acrylic. If the countdown reads backwards or upside
   down: **Settings → LED screen → Mirror for the acrylic reflector** and/or **Rotate output 180°**
   (saved). Set the volume with **Settings → Robot volume** / **Test beep on robot**.

---

## 6. Fully autonomous (starts by itself, phone only)

Once section 5 works:

```sh
mkdir -p ~/.config/autostart && cp systemd/deskbuddy.desktop ~/.config/autostart/
```

The Pi logs into its desktop automatically, so after every boot DeskBuddy starts ~5 s later in
full robot mode: cat fullscreen, sensors running, waiting for your phone. Put the robot somewhere
safe before rebooting. From then on everything is done from the phone (focus sessions, Follow
person, volume, mirror...); **Follow person** is remembered between boots.

* Log: `~/deskbuddy.log` (the pairing code is in there too).
* Turn autostart off: `rm ~/.config/autostart/deskbuddy.desktop`.
* Working on the code while it is running: stop it first with `pkill -f web_app.py`
  (only one copy may own the camera and motors), then start your test command.

**Demos away from home (class, campus):** campus Wi-Fi usually blocks phones from reaching other
devices, so use your **phone's hotspot**. Connect the Pi to it once while you have a terminal
(`sudo nmcli dev wifi connect "<hotspot name>" password "<password>"`, or the Pi's Wi-Fi menu);
afterwards it joins automatically. Turn on the hotspot, power the robot, tap it 4 times to see
its address, open that on the phone.

---

## Troubleshooting

| Problem | Fix |
|---|---|
| Nothing on the Pi screen | Was `--display` in the command? Check the terminal for errors. **Open LED screen** in the app opens it again |
| The robot doesn't react to anything | `--demo` is simulation only. Use `scripts/start_deskbuddy.sh` for the real robot |
| Phone can't open the page | `--host lan` in the command? `http://`, not `https://`? Same Wi-Fi? Apartment/campus Wi-Fi may block it: use your phone's hotspot. Tap the robot 4 times for its current address |
| "Address already in use" | Another copy is running (maybe the autostarted one): `pkill -f web_app.py` |
| "Camera is busy" | Another program has the camera: `pkill -f web_app.py`, `pkill -f test_ev.py` |
| Screen is portrait / upside down | Section 1 |
| Cat or text backwards through the acrylic | Settings → LED screen → Mirror / Rotate |
| Wheels won't move | Read the reason on the Robot tab. A cliff on *edge* blocks that direction; **Stop robot** needs **Reset safety** |
| Wheels hum but don't turn | Raise `min_duty` or `kick_seconds` in `config.deskbuddy.json` |
| Robot turns away from you when following | Flip `turn_invert` |
| Taps not noticed / too sensitive | `tap_threshold` in `config.deskbuddy.json` (lower = more sensitive) |
| No sound | `--sound` in the command? Settings → volume; `audio_device` (3.5 mm jack = `plughw:CARD=Headphones,DEV=0`) |
| Anything else | Read the terminal (or `~/deskbuddy.log`): every state change, sound and safety stop is logged |

Automated tests (no hardware needed): `python3 -m unittest discover -s tests` (141 tests).
