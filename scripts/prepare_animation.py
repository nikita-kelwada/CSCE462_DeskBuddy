"""Convert a downloaded GIF/APNG/WebP into a Pygame atlas, once on a development PC.
Usage: .venv/bin/python scripts/prepare_animation.py source.png assets/fluent_cat
Pillow is a build dependency only; the robot plays the resulting PNG with Pygame.
"""
import argparse
import hashlib
import json
import math
from pathlib import Path


def prepare(source, destination, columns=12):
    from PIL import Image
    destination.mkdir(parents=True, exist_ok=True)
    frames, durations = [], []
    with Image.open(source) as animation:
        start = 1 if animation.info.get('default_image') else 0
        for index in range(start, getattr(animation, 'n_frames', 1)):
            animation.seek(index)
            frames.append(animation.convert('RGBA').copy())
            durations.append(max(0.02, animation.info.get('duration', 100) / 1000))
    if not frames:
        raise ValueError('Source contains no animation frames')
    width, height = frames[0].size
    columns = min(columns, len(frames))
    atlas = Image.new('RGBA', (columns * width, math.ceil(len(frames) / columns) * height))
    for index, frame in enumerate(frames):
        atlas.paste(frame, ((index % columns) * width, (index // columns) * height))
    atlas.save(destination / 'cat.png', optimize=True)
    manifest = {
        'version': 1, 'sheet': 'cat.png', 'frame_size': [width, height],
        'columns': columns, 'durations': durations,
        'source_sha256': hashlib.sha256(source.read_bytes()).hexdigest(),
    }
    (destination / 'animation.json').write_text(json.dumps(manifest, indent=2) + '\n')
    print(f'Prepared {len(frames)} frames, {sum(durations):.3f}s loop, {width}x{height}')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source', type=Path)
    parser.add_argument('destination', type=Path)
    args = parser.parse_args()
    prepare(args.source, args.destination)
