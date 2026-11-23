"""Pre-rendered cat playback: one PNG atlas, no 3D engine or image decoder at runtime."""
from bisect import bisect_right
import json
import math
from pathlib import Path

from behaviors import State


class SpriteCharacter:
    def __init__(self, pygame, pack):
        self.pygame = pygame
        pack = Path(pack)
        data = json.loads((pack / 'animation.json').read_text())
        if data.get('version') != 1:
            raise ValueError('Unsupported animation manifest version')
        self.width, self.height = data['frame_size']
        self.columns = data['columns']
        durations = data['durations']
        if (any(type(v) is not int or v <= 0 for v in (self.width, self.height, self.columns))
                or not durations or any(not math.isfinite(v) or v <= 0 for v in durations)):
            raise ValueError('Invalid animation geometry or frame durations')
        sheet = (pack / data['sheet']).resolve()
        if not sheet.is_relative_to(pack.resolve()):
            raise ValueError('Animation sheet must be inside its pack')
        self.sheet = pygame.image.load(str(sheet)).convert_alpha()
        expected = (self.columns * self.width,
                    math.ceil(len(durations) / self.columns) * self.height)
        if self.sheet.get_size() != expected:
            raise ValueError('Sprite sheet dimensions do not match animation manifest')
        self.ends = []
        elapsed = 0.0
        for duration in durations:
            elapsed += duration
            self.ends.append(elapsed)
        self.duration = elapsed
        self.cached_key = self.cached_frame = None

    def frame_index(self, elapsed):
        return min(bisect_right(self.ends, max(0, elapsed) % self.duration), len(self.ends) - 1)

    def draw(self, pygame, surface, companion, now):
        state = companion.state
        elapsed = max(0, now - companion.entered)
        # This source has one full-body loop. State overlays add reactions without
        # switching to unrelated characters or pretending it includes a sleep pose.
        index = 0 if state == State.SLEEPING else self.frame_index(elapsed)
        size = max(16, min(360, surface.get_height() - 80, surface.get_width() - 40))
        key = (index, size)
        if key != self.cached_key:
            x, y = (index % self.columns) * self.width, (index // self.columns) * self.height
            source = self.sheet.subsurface((x, y, self.width, self.height))
            self.cached_frame = pygame.transform.smoothscale(source, (size, size))
            self.cached_key = key
        cx, cy = surface.get_width() // 2, surface.get_height() // 2
        if state == State.GREETING:
            cy -= round(8 * abs(math.sin(elapsed * 4)))
        elif state == State.SLEEPING:
            cy += round(2 * math.sin(elapsed * 1.5))
        surface.blit(self.cached_frame, self.cached_frame.get_rect(center=(cx, cy)))
        if state == State.SLEEPING:
            # Small rising Z strokes, all against the pure black display.
            for i in range(3):
                x, y = cx + size // 4 + i * 17, cy - size // 4 - i * 23
                pygame.draw.lines(surface, (140, 190, 235), False,
                                  [(x, y), (x+12, y), (x, y+12), (x+12, y+12)], 2)
        elif state == State.FOCUS:
            remaining = companion.timer.remaining(now) / companion.config.focus_seconds
            if remaining > 0:
                pygame.draw.arc(surface, (105, 240, 255), (cx-72, cy+size//2-6, 144, 16),
                                0, max(0.001, math.pi * remaining), 2)
        if state in (State.CELEBRATION, State.BREAK) or now < companion.react_until:
            count = 14 if state == State.CELEBRATION else 6
            for i in range(count):
                angle = i * math.tau / count + elapsed * 0.5
                radius = size * (0.43 + 0.025 * math.sin(elapsed * 4 + i))
                x, y = cx + round(math.cos(angle) * radius), cy + round(math.sin(angle) * radius)
                color = (255, 205, 120) if i % 2 else (105, 240, 255)
                pygame.draw.line(surface, color, (x-3, y), (x+3, y), 2)
                pygame.draw.line(surface, color, (x, y-3), (x, y+3), 2)
