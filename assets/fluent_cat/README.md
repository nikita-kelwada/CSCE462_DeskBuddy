# Free animated cat

Artwork: Microsoft Fluent Emoji Animated, Cat.
Source: https://github.com/microsoft/fluentui-emoji-animated
Pinned commit: daa0365c09795789ed2bc6e8b228c97736cb6669
Original APNG: https://media.githubusercontent.com/media/microsoft/fluentui-emoji-animated/daa0365c09795789ed2bc6e8b228c97736cb6669/assets/Cat/animated/cat_animated.png
License: MIT, Copyright (c) Microsoft Corporation. See LICENSE.txt.

`cat.png` is a lossless atlas of the original 72 composited 256x256 frames.
`animation.json` preserves the source timing (42 ms/frame; 3.024 s total).
No model conversion, 3D rendering or generated artwork is involved.

The upstream art provides one full-body animation, not six distinct poses.
The application adds greeting bobbing, sleep breathing/Z marks, focus progress,
and break/tap/celebration sparkles. The sleep state has no curled sleeping pose.
The original cat body remains the same across states.

Prepared with scripts/prepare_animation.py and Pillow. Pygame alone plays the
finished sheet; no Pillow, Blender, network or runtime downloads are needed.
