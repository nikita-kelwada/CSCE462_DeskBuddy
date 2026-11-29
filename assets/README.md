# Active Deskbuddy assets

- `cats/MochiFree/Idle.png`: original idle and sitting frames; also the web logo.
- `cats/MochiFree/Box3.png`: box animation and celebration fallback.
- `cats/PochiFree/FreeSprites.png`: sleeping frames. Other art on the same source
  sheet is retained because the sleeping frames share that PNG.
- `cats/Siamese/JumpCatttt.png`: original 13-frame approach animation from the
  user's AllCatsDemo archive; see its accompanying source note.
- `cats/CatUIFree/free.png`: browser play/pause/paw button artwork.
- `models/`: shared YuNet face and NanoDet person models, loaded locally.

The app and hardware diagnostics both read this directory. Paths are anchored
in `deskbuddy/paths.py`, so assets work independently of the shell's current folder.
The default `character_pack` is `assets/cats`.

Unused Blender downloads, the legacy Fluent cat, duplicate cat packs and duplicate
model files were removed. No asset conversion or Blender installation is needed.
The local Pixelify Sans font and its OFL license remain in `web/fonts/`.

Optional user sound overrides are `greeting.wav`, `notification.wav`,
`celebration.wav`, and `tap.wav` here for the Pygame backend, or
`cat_sounds/<name>.wav` for the cat-sound backend. They are not bundled.
