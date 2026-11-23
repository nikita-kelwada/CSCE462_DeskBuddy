# CatMegaFree animation system

The holographic window shows the animated cat on RGB `(0, 0, 0)`, plus only the
three requested text overlays: an active focus countdown, temporary earned XP,
and a temporary level-up message. There are no work props, care controls, camera
images, buttons, or task lists on the LED screen. Controls stay on the web app.

## Run the standalone display

From the project directory, with `requirements.txt` installed:

```sh
.venv/bin/python sprite_demo.py
```

It opens a separate 800×480 Pygame window, without accessing motors, sensors,
camera, or the web server. Keyboard controls work when that window has focus;
only this terminal prints their labels:

| Key | Software event |
| --- | --- |
| F | Start/stop the demonstration focus countdown; no working animation |
| T / H | Show demonstration +20 / +15 XP; animations continue unchanged |
| L | Show a demonstration level-up notification |
| C | Simulate focus-session completion; return to normal after celebration |
| S | Request sleep / wake at the next animation boundary |
| A | Report activity and restore automatic sleep rules |
| Space | Pause/resume animation only; countdown and notification deadlines continue |
| M | Toggle horizontal mirroring |
| Q / Escape | Close the window |

No real task or habit is created by these demonstration keys.

For the attached LED/HDMI display, choose its SDL display index:

```sh
.venv/bin/python sprite_demo.py --fullscreen --display 1 --mirror
```

Use `--display 0` for a single display. `--width`, `--height`, and integer
`--scale` adjust the output; the default normalized frame size is 64×64 with scale
4. Pick a scale that fits the chosen screen. SDL monitor ordering and physical
reflection alignment must be checked on the actual Pi/display.

For a repeatable software-only check:

```sh
SDL_VIDEODRIVER=dummy SDL_AUDIODRIVER=dummy .venv/bin/python sprite_demo.py \
  --scripted --duration 10 --screenshot /tmp/cat.png
.venv/bin/python -m unittest discover -s tests -p 'test_pet_animation.py' -v
```

The scripted mode injects focus, XP, level-up, completion, sleep, and wake events.
The standalone countdown is only a display-test source; integrated operation reads
the existing companion focus timer. `--no-night` disables nighttime behavior for daytime-style
testing at any clock hour. `--start sleeping` or `--start box` previews those
sequences; the normal mode always starts with idle.

## Inspected source regions

All rectangles below are `(x, y, width, height)` in original PNG pixels, with the
origin at the top-left. The loader reads the original PNGs directly; no manual
frame export, generated atlas, Pillow, or Blender is required.

| Clip | Source | Frame rectangles | FPS |
| --- | --- | --- | --- |
| Idle | `MochiFree/Idle.png`, 320×32 | `(0,0,32,32)` through `(288,0,32,32)`, ten frames spaced 32 px horizontally | 8 |
| Box | `MochiFree/Box3.png`, 128×32 | `(0,0,32,32)`, `(32,0,32,32)`, `(64,0,32,32)`, `(96,0,32,32)` | 6 |
| Sleeping | `PochiFree/FreeSprites.png`, 256×435 | `(0,128,64,64)`, `(64,128,64,64)`, `(128,128,64,64)`, `(192,128,64,64)` | 3 |
| Sitting | First frame of Idle | A held existing pose; not a newly drawn or dedicated sitting animation | 1 |

The mixed Pochi sheet is mapped by explicit regions in `catmega_assets.py`, not by
applying a uniform grid to its cats, bowls, tree, bags and objects. The upper
seated sequence looks tearful; the next pair is a startled reaction. Neither is
presented as eating, running, jumping, or a happy animation. No clear running or
jumping sequence exists in these supplied PNGs, so those actions are omitted.

Idle and box are the Mochi cat; sleeping comes from the differently styled Pochi
cat. The source art therefore changes colour/style when sleeping. This is a
limitation of the supplied sheets, not a claimed seamless single-character pack.
No new art was made to hide that difference.

The 32×32 Mochi frames are doubled to a 64×64 transparent canvas using nearest
neighbour scaling. Pochi frames stay at native 64×64 resolution. This retains the
original pixels and keeps animation canvases/baselines consistent.

`CatUIFree/free.png` is also loaded with transparency and explicit UI crops:

| Element | Region |
| --- | --- |
| Status artwork | `(0,0,80,32)`; contains a baked-in number, not live application data |
| Red / blue bars | `(25,6,53,7)` / `(25,12,53,7)` |
| Play outline / filled | `(128,0,16,16)` / `(144,0,16,16)` |
| Pause / stop | `(160,0,16,16)` / `(176,0,16,16)` |
| Add / check / close | `(128,16,16,16)` / `(160,16,16,16)` / `(128,32,16,16)` |
| Paw buttons | `(64,32,16,16)`, `(80,32,16,16)`, `(96,32,16,16)` |

These crops are available under `assets.ui` for a future separate dashboard.
They are never drawn in the holographic display. Loading artwork does not add UI
or gameplay behavior.

## Behavior policy

- With the bundled sheets, normal and focus share idle/sitting/box with weights
  75/20/5. Optional waiting/licking/chilling/box variants enter normal mode at low
  weights, so idle remains the majority. Once those sheets are supplied, focus
  selects waiting (40), licking (20), chilling (25), Box1 (6), Box2 (6), Box3 (3),
  omitting unavailable names and renormalizing. There is no special working scene.
  A selection can repeat; it does not imply a visible switch.
- A normal choice is held for 7–14 seconds, then selection waits until the current
  cycle finishes. There is no rapid random switching or interruption mid-cycle.
- Explicit animation completion events can queue a short celebration. Focus completion also clears
  the background focus flag. When the original Dance/Excited sheets are supplied, those become the celebration
  choices and avoid repeating the previous choice when both exist. Until then,
  the verified box-peek remains the fallback. Watermarked reference poses are not
  used as animation frames.
- Celebration lasts at least three seconds and ends at a complete cycle boundary,
  returning to idle and then normal weighted selection. A task/habit completion
  during focus preserves the background focus flag.
- Nighttime defaults to 22:00–07:00 in the Pi OS local clock. Inactivity defaults
  to five minutes in the standalone demo. Active focus suppresses inactivity
  sleep; nighttime still applies. Use activity/presence events to reset inactivity.
- Sleep/wake requests also wait for the current cycle boundary. Completion events
  received while nighttime sleeping are held until wake. Bursts coalesce rather
  than building an unbounded animation queue.
- Delta time advances frames without blocking delays. A delayed render can skip
  elapsed frames within the current clip, as normal real-time playback does; it
  never replays a backlog of random scene changes.

## Reuse the modules

```python
from catmega_assets import load_catmega_assets
from pet_animation import PetAnimationBehavior

assets = load_catmega_assets(fps={"idle": 8, "sleeping": 3})
pet = PetAnimationBehavior(assets.animations)

# Event hooks from a separate dashboard:
pet.set_focus(True)
pet.activity()
pet.completion("focus")      # clears focus, queues celebration

# Inside the existing Pygame loop:
pet.update(dt_seconds)
screen.fill((0, 0, 0))
pet.draw(screen, scale=4)
pygame.display.flip()
```

`sprite_animation.py` provides standalone sheet extraction, looping/one-time
players, animation switching, pause/restart, and cached nearest-neighbour scaling.
`pet_animation.py` contains only selection/event policy. `catmega_assets.py` owns
the source coordinates. Paths resolve relative to the project, not the shell's
current directory. Missing/wrong-size assets and invalid regions fail clearly.

The existing `Display` uses `CatMegaCharacter` when `character_pack` selects
`CatMegaFree` (now the default). `web_app.py --display` opens that separate window
and shares the controller's focus/session state. Its existing task completion
endpoint now shows the configured XP amount when a task changes from unfinished to done,
without requesting a different cat animation.
There is a public habit-completion hook, but this change does **not** implement a
habit tracking feature. Timers and controls remain in their existing modules/web
interface. The web app has no camera image endpoint or camera preview.

For standalone robot mode (`main.py`), completion counts come from the existing
companion state machine. For the display-only demo, no robot application is needed.
Legacy Fluent/procedural renderers remain selectable explicitly, but they are not
the new cat-only renderer. No physical Raspberry Pi display has been tested here.

## Additional referenced animation sheets

The references selected by the user are not currently included in CatMegaFree.
The loader now accepts original `Dance.png`, `Excited.png`, `Waiting.png`,
`Licking.png`, `Chilling.png`, `Box1.png`, and `Box2.png` in either MochiFree or
PochiFree (case-insensitive filenames). No fake files or recreated frames have
been generated. The existing Box3.png remains the `box` clip.

This optional loader supports one horizontal row of square 32×32 or 64×64 cells,
normalizing to the common 64×64 canvas without smoothing. A different sheet
layout needs inspection and an explicit region map; it fails clearly rather
than guessing. Duplicate versions of one name in both folders also fail clearly.
Frame rates are configured in `DEFAULT_FPS` or via the loader's `fps` overrides.

Dance and Excited are reserved for task/habit/focus completion. Waiting, Licking,
Chilling and the box variants are natural focus poses, with no extra UI or work
props. Normal transitions still wait 7–14 seconds and a complete cycle boundary.
Tests use synthetic strips to verify optional loading/selection until the real
sheets are supplied; these fixtures are not presented as the actual animations.

## LED text overlays and larger cat

At 800×480, the demo now draws a 384×384 animation canvas (scale 6), up from
256×256. The integrated character adapter automatically chooses the largest
integer scale that fits while reserving vertical text space. Source transparency
and nearest-neighbour scaling are retained. The visible cat is smaller than its
canvas because the original sprites include transparent padding.

`display_overlays.py` is independent of the animation scheduler:

- Focus: reads the existing `Companion.timer`, formats remaining time with
  `MM:SS`, and caches its rendered text until the whole-second value changes.
  Only visible in focus while time remains; stopped, expired, idle and break
  sessions hide it. A paused session keeps its remaining time frozen.
- XP: `+X XP` above the cat for two monotonic seconds. Rapid rewards are combined
  and the two-second display window starts from the newest reward.
- Level up: `LEVEL UP!  Lv. N` above the cat for three monotonic seconds. If XP
  overlaps, the messages stack without replacing each other.
- Task/habit XP and level notifications never restart, switch, or pause the pet.
  Animation pause also does not pause countdown/notification time.
- The entire output, including text, is mirrored together for the reflector.

The renderer receives XP amounts and level-up events; it does **not** implement
or persist a reward ledger or determine when a level is earned. Configurable
`task_xp` (20) and `habit_xp` (15) are the current task/habit display-event defaults.
The future authoritative progress system can pass its actual amounts explicitly:

```python
character.completion("task", xp=25)      # or "habit"; text only, no clip change
character.earned_xp(25)                  # notification hook alone
character.level_up(3)                    # event supplied by the progress system
character.completion("habit", xp=15, new_level=3)
```

The existing task API uses the configured display amount. Habit/level hooks are
ready for their separate data-model integration; the demo's H/L keys simulate
those events and do not create habits or calculate levels.

Test with `python -m unittest discover -s tests -p 'test_display_overlays.py' -v`.
The updated [5:3 animated preview](previews/pet-5x3-overlays-animated.gif) uses the
same Pygame renderer and original sprites, at 800×480 (assumed landscape screen).
