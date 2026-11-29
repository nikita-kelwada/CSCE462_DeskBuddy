# Deskbuddy cat animations

The original source PNGs live under `assets/cats/`. They are loaded by
`deskbuddy/catmega_assets.py`, played by `deskbuddy/pet_animation.py` and drawn by
`deskbuddy/catmega_character.py`. No Blender model or conversion step is needed.

| Clip | Source under `assets/cats/` | Frames | FPS |
|---|---|---:|---:|
| Idle | `MochiFree/Idle.png` | 10 x 32x32 cells | 8 |
| Sitting | First idle frame | 1 held pose | 1 |
| Box | `MochiFree/Box3.png` | 4 x 32x32 cells | 6 |
| Sleeping | `PochiFree/FreeSprites.png` | 4 x 64x64 regions at y=128 | 3 |
| Approaching | `Siamese/JumpCatttt.png` | 13 x 32x32 cells | 10 |

Small cells are normalized to 64x64 with nearest-neighbor scaling. Horizontal
placement uses visible pixel bounds so transparent margins do not leave the cat
off-center. Vertical sprite coordinates are preserved, retaining the jump arc.
Idle/box are Mochi, sleep is Pochi and approach is Siamese; their styles differ.
The Siamese source note is retained alongside its PNG.

Approach loops only while the follower actually drives both wheels forward.
Stopping, reversing or turning in place restores the original ambient cat. Idle,
sitting and occasional box poses remain the normal pool. Focus retains the
equipped avatar; approaching uses that avatar's movement strip. The integrated display keeps celebration effects on the equipped cat, using its
idle clip when no dedicated celebration sheet exists. Box/sleeping remain distinct
original-art poses. Waiting uses the equipped idle cat with its shared question
mark and waiting text.

`deskbuddy/cat_effects.py` adds greetings, reactions, confetti and the page-turning
book used during focus. `deskbuddy/display_overlays.py` renders the larger focus
countdown and brief XP/level text. The countdown reads the existing focus timer;
it does not run a separate clock. A paused timer does not pause the cat.

The screen faces the user directly; keep `mirror: false`. The browser controls
sessions and shows actual idle-sprite previews for the avatar shop, with no physical
display canvas or camera stream. Start the cat with `--display`.
The UI sprite sheet `CatUIFree/free.png` also supplies browser button artwork.

## Preview without hardware

```sh
python sprite_demo.py
python web_app.py --demo --display
```

The standalone preview has F for a sample focus countdown, T/H for sample XP,
L for level-up, C for completion, S for sleep/wake, Space for animation pause,
and Q/Escape to quit. Demo rewards do not create tasks, habits or a persistent XP ledger.

For an export without opening a screen:

```sh
SDL_VIDEODRIVER=dummy SDL_AUDIODRIVER=dummy python sprite_demo.py --scripted --duration 10 --screenshot /tmp/cat.png
```

An earlier [sprite/overlay reference](previews/pet-5x3-overlays-animated.gif) is kept
as a source-art preview. The current integrated effects and screen geometry come
from the running application, not that historical GIF.

## Rendering checks

```sh
python -m unittest discover -s tests -p 'test_pet_animation.py'
python -m unittest discover -s tests -p 'test_display_overlays.py'
```

The default loader supports additional original 32px/64px horizontal sheets named
Dance, Excited, Waiting, Licking, Chilling, Box1 and Box2 if supplied later. They are
not bundled or required. Inspect any new sheet before mapping its frames.

The integrated dashboard supports purchased idle/approach avatar pairs. See
[the inspected asset manifest and fallback rules](XP_AVATARS.md). Standalone
preview XP/level keys remain demonstration overlays, not wallet or level features.
