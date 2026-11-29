The default holographic character loads the user's original CatMegaFree sheets
from ../CatMegaFree. No frame separation or asset conversion is needed. See
../docs/SPRITES.md for the inspected regions, animation policy and demo controls.
Only the cat is drawn on black; UI crops remain separate from the LED renderer.

The preserved legacy character is the free, pre-rendered Microsoft Fluent animated cat in
fluent_cat/. Its original license, source, and adaptation notes are included there.
Pygame loads a single PNG atlas and follows the frame timing in animation.json.

config.py's character_pack selects an asset pack, relative to the project root.
A missing pack uses the original procedural ghost. An invalid pack reports an
error rather than silently displaying broken artwork.

CatPilot.blend and catPilotTex.png are preserved downloads. The application does
not open these files or invoke Blender. They are not required to run the cat.

Optional sound overrides: greeting.wav, notification.wav, celebration.wav, tap.wav.
The original procedural character remains available as a fallback in ../display.py.
