"""Reusable alpha-preserving sprite extraction and delta-time animation.

No GPIO, application state, productivity logic, or window creation lives here.
Call update(seconds) from the host application's existing event/render loop.
"""
from dataclasses import dataclass
import math
from pathlib import Path

import pygame


def _positive_number(value, name):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value <= 0:
        raise ValueError(f'{name} must be positive and finite')
    return value


def pixel_scale(surface, *, factor=None, size=None):
    """Nearest-neighbour scaling; integer factors preserve uniform pixel blocks."""
    if (factor is None) == (size is None):
        raise ValueError('Provide exactly one of factor or size')
    if factor is not None:
        if type(factor) is not int or factor < 1:
            raise ValueError('Scale factor must be a positive integer')
        size = (surface.get_width() * factor, surface.get_height() * factor)
    if len(size) != 2 or any(type(v) is not int or v <= 0 for v in size):
        raise ValueError('Size must contain two positive integers')
    return pygame.transform.scale(surface, size)  # deliberately not smoothscale


class SpriteSheet:
    def __init__(self, path, expected_size=None):
        self.path = Path(path)
        source = pygame.image.load(str(self.path))
        # convert_alpha needs an existing display mode. Loading itself also works
        # in tooling/tests before the application creates a window.
        self.surface = source.convert_alpha() if pygame.display.get_surface() is not None else source.copy()
        if expected_size is not None and self.surface.get_size() != tuple(expected_size):
            raise ValueError(f'{self.path}: expected {tuple(expected_size)}, got {self.surface.get_size()}')

    def frame(self, region):
        """Extract (x, y, width, height), measured from the PNG's top-left."""
        values = tuple(region)
        if len(values) != 4 or any(type(v) is not int for v in values):
            raise ValueError('Region must be four integer pixel coordinates')
        x, y, width, height = values
        if min(x, y) < 0 or min(width, height) <= 0 or x+width > self.surface.get_width() or y+height > self.surface.get_height():
            raise ValueError(f'{self.path.name}: region {values} lies outside the sheet')
        return self.surface.subsurface(values).copy()

    def regions(self, regions):
        return tuple(self.frame(region) for region in regions)

    def horizontal_strip(self, frame_size, count, origin=(0, 0)):
        if type(count) is not int or count < 1:
            raise ValueError('Frame count must be a positive integer')
        if len(frame_size) != 2 or any(type(v) is not int or v < 1 for v in frame_size):
            raise ValueError('Frame size must contain two positive integers')
        width, height = frame_size
        x, y = origin
        return self.regions([(x + i*width, y, width, height) for i in range(count)])


@dataclass(frozen=True)
class AnimationClip:
    frames: tuple
    fps: float = 8
    loop: bool = True

    def __post_init__(self):
        object.__setattr__(self, 'frames', tuple(self.frames))
        _positive_number(self.fps, 'FPS')
        if type(self.loop) is not bool:
            raise ValueError('Loop must be a boolean')
        if not self.frames or any(not isinstance(frame, pygame.Surface) for frame in self.frames):
            raise ValueError('An animation needs one or more Pygame surfaces')
        if len({frame.get_size() for frame in self.frames}) != 1:
            raise ValueError('Frames within one clip must share a canvas size')

    @property
    def duration(self):
        return len(self.frames) / self.fps


class AnimationPlayer:
    def __init__(self, clip, *, loop=None):
        if loop is not None and type(loop) is not bool:
            raise ValueError('Loop override must be a boolean')
        self.clip = clip
        self.loop = clip.loop if loop is None else loop
        self.elapsed = 0.0
        self.finished = False
        self.paused = False

    @property
    def frame_index(self):
        # Tolerance avoids landing on the previous frame at exact float boundaries.
        return min(int(self.elapsed * self.clip.fps + 1e-9), len(self.clip.frames)-1)

    @property
    def frame(self):
        return self.clip.frames[self.frame_index]

    def restart(self):
        self.elapsed, self.finished = 0.0, False

    def update(self, dt):
        if isinstance(dt, bool) or not isinstance(dt, (int, float)) or not math.isfinite(dt) or dt < 0:
            raise ValueError('Delta time must be finite, nonnegative seconds')
        if self.paused or self.finished:
            return
        # Modulo is constant-time even after a long frame; no frame-by-frame loops.
        if self.loop:
            self.elapsed = (self.elapsed + dt) % self.clip.duration
        else:
            self.elapsed = min(self.clip.duration, self.elapsed + dt)
            self.finished = self.elapsed >= self.clip.duration


class AnimationManager:
    """Switch clips without restarting on repeated state updates.

    play('box', loop=False, return_to='idle') plays once then returns to idle.
    completed_animation reports the one-shot that completed during the last update.
    Scaled frames are cached until the clip or requested integer scale changes.
    """
    def __init__(self, animations, initial='idle'):
        self.animations = dict(animations)
        self.name = None
        self.player = None
        self.return_to = None
        self.completed_animation = None
        self._scaled_key = None
        self._scaled_frames = None
        self.play(initial)

    def play(self, name, *, restart=False, loop=None, return_to=None):
        if name not in self.animations:
            raise KeyError(f'Unknown animation: {name}')
        if return_to is not None and return_to not in self.animations:
            raise KeyError(f'Unknown return animation: {return_to}')
        if loop is not None and type(loop) is not bool:
            raise ValueError('Loop override must be a boolean')
        if self.name == name and not restart:
            return False
        paused = self.player.paused if self.player is not None else False
        self.player = AnimationPlayer(self.animations[name], loop=loop)
        self.player.paused = paused
        self.name, self.return_to = name, return_to
        self._scaled_key = self._scaled_frames = None
        return True

    def update(self, dt):
        self.completed_animation = None
        remaining = max(0, self.player.clip.duration - self.player.elapsed)
        was_finished = self.player.finished
        self.player.update(dt)
        if self.player.finished and not was_finished:
            self.completed_animation = self.name
            if self.return_to is not None:
                target = self.return_to
                self.play(target, restart=True)
                self.player.update(max(0, dt - remaining))

    @property
    def frame(self):
        return self.player.frame

    def scaled_frame(self, factor=1):
        if type(factor) is not int or factor < 1:
            raise ValueError('Scale factor must be a positive integer')
        key = (self.name, factor)
        if key != self._scaled_key:
            self._scaled_frames = tuple(pixel_scale(frame, factor=factor) for frame in self.player.clip.frames)
            self._scaled_key = key
        return self._scaled_frames[self.player.frame_index]

    def draw(self, target, *, center=None, scale=1, mirror=False, center_visible=False):
        frame = self.scaled_frame(scale)
        if mirror:
            frame = pygame.transform.flip(frame, True, False)
        rect = frame.get_rect(center=center or target.get_rect().center)
        position = rect.topleft
        if center_visible:
            # Sprite cells have uneven transparent margins. Center the visible
            # silhouette horizontally; keep Y unchanged so jump arcs still move.
            bounds = frame.get_bounding_rect()
            if bounds.width:
                position = (rect.left + rect.width//2 - bounds.centerx, rect.top)
        target.blit(frame, position)
        # Effects and text use the stable canvas anchor, not shifting padding.
        return rect
