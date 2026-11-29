"""Explicit, inspected CatMegaFree regions. Original PNG files stay intact."""
from dataclasses import dataclass
from pathlib import Path
import pygame

from .sprite_animation import AnimationClip, SpriteSheet, pixel_scale

from .paths import CATS
from .avatars import avatar_for

DEFAULT_ROOT = CATS
DEFAULT_FPS = {'idle':8, 'box':6, 'sleeping':3, 'sitting':1, 'approach':10,
               'dance':8, 'excited':8, 'waiting':6, 'licking':6,
               'chilling':3, 'box1':6, 'box2':6}
OPTIONAL_CLIPS = ('dance','excited','waiting','licking','chilling','box1','box2')


def load_avatar_animations(avatar_id, *, idle_fps=8, movement_fps=10, sitting_fps=1):
    """Use the selected strips, including the existing first-idle-frame sitting pose."""
    avatar = avatar_for(avatar_id)
    clips = {}
    for kind, name, frames, rate in (('idle','idle',avatar.idle_frames,idle_fps),
                                      ('movement','approach',avatar.movement_frames,movement_fps)):
        sheet = SpriteSheet(avatar.path(kind), (frames*32,32))
        clips[name] = AnimationClip(tuple(pixel_scale(frame,factor=2)
                                         for frame in sheet.horizontal_strip((32,32),frames)),rate)
    clips['sitting'] = AnimationClip((clips['idle'].frames[0],),sitting_fps)
    return clips

# Rectangles are (x, y, width, height) in ORIGINAL PNG pixels. This is a per-region
# map, not a blanket tile grid over the mixed Pochi sheet. Keep sleeping Z marks.
POCHI_ANIMATIONS = {
    'sleeping': ((0,128,64,64), (64,128,64,64), (128,128,64,64), (192,128,64,64)),
}
POCHI_OBJECTS = {
    'food_bowl_blue': (9,207,43,37),
    'food_bowl_tan': (74,207,43,37),
    'food_bowl_purple': (139,208,43,37),
    'food_bowl_white': (204,208,43,37),
    'cat_tree': (0,256,96,179),
    'food_bag': (208,256,48,80),
}
UI_REGIONS = {
    'status_panel': (0,0,80,32),  # includes a baked-in number: artwork preview only
    'red_bar': (25,6,53,7),
    'blue_bar': (25,12,53,7),
    'red_fill': (27,8,49,3),
    'blue_fill': (27,14,31,3),
    'play_outline': (128,0,16,16),
    'play_filled': (144,0,16,16),
    'pause': (160,0,16,16),
    'stop': (176,0,16,16),
    'add_outline': (128,16,16,16),
    'add_filled': (144,16,16,16),
    'check_outline': (160,16,16,16),
    'check_filled': (176,16,16,16),
    'close': (128,32,16,16),
    'minus': (160,32,16,16),
    'help': (128,48,16,16),
    'reset': (160,48,16,16),
    'paw_peach': (64,32,16,16),
    'paw_tan': (80,32,16,16),
    'paw_cream': (96,32,16,16),
    'cat_bubble_cream': (0,32,32,32),
    'cat_bubble_peach': (32,64,32,32),
    'sleeping_cat_icon': (64,88,48,40),
}


@dataclass
class CatMegaAssets:
    animations: dict
    ui: dict
    objects: dict
    sheets: dict


def load_catmega_assets(root=None, *, fps=None):
    """Load the four originals once. fps optionally overrides rates by clip name."""
    root = DEFAULT_ROOT if root is None else Path(root)
    sheets = {
        'idle': SpriteSheet(root/'MochiFree'/'Idle.png', (320,32)),
        'box': SpriteSheet(root/'MochiFree'/'Box3.png', (128,32)),
        'pochi': SpriteSheet(root/'PochiFree'/'FreeSprites.png', (256,435)),
        'ui': SpriteSheet(root/'CatUIFree'/'free.png', (256,128)),
    }
    rates = DEFAULT_FPS.copy()
    if fps:
        unknown = set(fps) - set(rates)
        if unknown:
            raise ValueError(f'Unknown animation FPS overrides: {sorted(unknown)}')
        rates.update(fps)
    idle = tuple(pixel_scale(frame, factor=2) for frame in sheets['idle'].horizontal_strip((32,32), 10))
    animations = {'idle':AnimationClip(idle, rates['idle']),
                  'box':AnimationClip(tuple(pixel_scale(frame, factor=2) for frame in sheets['box'].horizontal_strip((32,32), 4)), rates['box']),
                  'sitting':AnimationClip((idle[0],), rates['sitting'])}
    for name, regions in POCHI_ANIMATIONS.items():
        animations[name] = AnimationClip(sheets['pochi'].regions(regions), rates[name])
    # Original AllCatsDemo Siamese strip: thirteen 32px cells, including the jump arc.
    # Keep Mochi idle/box and Pochi sleep unchanged; this clip is only for approach motion.
    approach_path = root/'Siamese'/'JumpCatttt.png'
    if approach_path.is_file():
        sheets['approach'] = SpriteSheet(approach_path, (416,32))
        frames = sheets['approach'].horizontal_strip((32,32), 13)
        animations['approach'] = AnimationClip(tuple(pixel_scale(frame,factor=2) for frame in frames), rates['approach'])
    # Optional sheets are not bundled in the supplied free download. Never
    # substitute the watermarked preview or invent frames when these are absent.
    # Support single-row 32px or 64px cells (the two inspected pack sizes); reject
    # other layouts clearly so their actual regions can be inspected first.
    for name in OPTIONAL_CLIPS:
        matches = [path for folder in ('MochiFree','PochiFree') for path in (root/folder).iterdir()
                   if path.is_file() and path.name.casefold() == f'{name}.png']
        if len(matches) > 1:
            raise ValueError(f'Ambiguous {name} sheet: keep one version in the asset folders')
        if not matches:
            continue
        path = matches[0]
        sheet = SpriteSheet(path)
        width, height = sheet.surface.get_size()
        if height not in (32,64) or width < height or width % height:
            raise ValueError(f'{path.name}: expected a horizontal strip of 32x32 or 64x64 frames; inspect this sheet before mapping another layout')
        sheets[name] = sheet
        frames = sheet.horizontal_strip((height,height),width//height)
        animations[name] = AnimationClip(tuple(pixel_scale(frame,factor=64//height) for frame in frames), rates[name])
    objects = {name:sheets['pochi'].frame(rect) for name,rect in POCHI_OBJECTS.items()}
    ui = {name:sheets['ui'].frame(rect) for name,rect in UI_REGIONS.items()}
    return CatMegaAssets(animations, ui, objects, sheets)
