# Lofi tracks for focus

DeskBuddy plays every audio file in this folder (mp3, ogg, wav, flac, m4a, opus), shuffled, on the
robot's speaker during focus only. It pauses while the cat makes a sound and stops for breaks.
The web page's **Lo-fi music** checkbox switches it on and off (`deskbuddy/lofi.py`).

Add tracks you have the rights to use, e.g. royalty-free lofi from Pixabay Music or the YouTube
Audio Library.

## Included tracks

`tad - *.mp3` (9 tracks, ~20 min): "lofi Compilation" by TAD, CC0 1.0 (public domain),
https://opengameart.org/content/lofi-compilation. Downloaded 2026-12-01.
Volume: lofi plays at `lofi_volume` (0.85) x the web volume slider. Around every cat sound the
music pauses for `lofi_sound_gap` (1.5 s) before and after. Folder: `lofi_dir`.
