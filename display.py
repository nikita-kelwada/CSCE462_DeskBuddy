"""Pygame renderer, adapted from the repository's original pepper_ghost.py artwork.
Loads a prepared sprite pack when present, with the original procedural fallback.
"""
import math
from pathlib import Path
from behaviors import State

BLACK = (0, 0, 0)
CYAN = (105, 240, 255)
PINK = (255, 125, 190)
WHITE = (235, 255, 255)


class PlaceholderCharacter:
    def draw(self, pygame, surface, companion, now):
        cx, cy = surface.get_width() // 2, surface.get_height() // 2
        radius = max(12, int(min(surface.get_width() * 0.18, surface.get_height() * 0.28)))
        cy += round(7 * math.sin(now * (3 if companion.state == State.CELEBRATION else 1.8)))
        state = companion.state
        blink = now % 4.2 < 0.14 or state == State.SLEEPING
        color = PINK if state in (State.CELEBRATION, State.BREAK) else CYAN
        # Original antenna, fins and open ghost silhouette, scaled to the display.
        pygame.draw.ellipse(surface, (8, 42, 55), (cx-radius, cy-radius, 2*radius, 2*radius), 3)
        pygame.draw.arc(surface, color, (cx-radius, cy-radius, 2*radius, 2*radius),
                        math.radians(205), math.radians(335), 5)
        pygame.draw.line(surface, color, (cx, cy-radius), (cx, cy-radius-25), 4)
        pygame.draw.circle(surface, PINK, (cx, cy-radius-29), 7)
        for sign in (-1, 1):
            ex = cx + sign * int(radius * 0.4)
            if blink:
                pygame.draw.line(surface, WHITE, (ex-17, cy-15), (ex+17, cy-15), 5)
            else:
                pygame.draw.ellipse(surface, WHITE, (ex-17, cy-38, 34, 46))
                pygame.draw.circle(surface, (18, 94, 120), (ex, cy-10), 10)
            fin_y = cy - 25 if state == State.GREETING and math.sin(now * 12) > 0 else cy + 50
            pygame.draw.line(surface, color, (cx+sign*(radius-18), cy+24),
                             (cx+sign*(radius+14), fin_y), 4)
        if state == State.SLEEPING:
            pygame.draw.ellipse(surface, PINK, (cx-8, cy+27, 16, 20), 3)
        elif now < companion.react_until or state == State.BREAK:
            pygame.draw.ellipse(surface, PINK, (cx-14, cy+18, 28, 38), 4)
        elif state == State.FOCUS:
            pygame.draw.line(surface, PINK, (cx-25, cy+37), (cx+25, cy+37), 5)
        else:
            pygame.draw.arc(surface, PINK, (cx-34, cy+4, 68, 55), math.pi, math.tau, 5)
        if state == State.CELEBRATION:
            for i in range(12):
                angle = now * 2 + i * math.tau / 12
                x = cx + round(math.cos(angle) * radius * 1.35)
                y = cy + round(math.sin(angle) * radius * 1.25)
                pygame.draw.circle(surface, PINK if i % 2 else CYAN, (x, y), 3)
        elif state == State.IDLE:
            for i in range(4):
                x = cx + round(math.sin(now * 0.5 + i * 1.7) * radius * 1.2)
                y = cy + round(math.cos(now * 0.7 + i) * radius * 1.2)
                pygame.draw.circle(surface, CYAN, (x, y), 2)
        elif state == State.FOCUS:
            total = companion.config.focus_seconds
            sweep = math.tau * companion.timer.remaining(now) / total
            if sweep > 0:
                pygame.draw.arc(surface, CYAN, (cx-radius-8, cy-radius-8, 2*radius+16, 2*radius+16),
                                -math.pi/2, -math.pi/2+sweep, 3)


class Display:
    def __init__(self, config, character=None):
        import pygame
        self.pygame, self.config = pygame, config
        pygame.display.init()
        pygame.font.init()
        self.screen = pygame.display.set_mode((config.width, config.height), pygame.FULLSCREEN if config.fullscreen else 0)
        pygame.display.set_caption("Holographic Desk Companion — simulation controls in README")
        self.canvas = pygame.Surface((config.width, config.height))
        self.font = pygame.font.Font(None, 22)
        if character is not None:
            self.character = character
        else:
            pack = Path(config.character_pack)
            if not pack.is_absolute():
                pack = Path(__file__).parent / pack
            if pack.name == 'CatMegaFree' or (pack / 'MochiFree' / 'Idle.png').is_file():
                from catmega_character import CatMegaCharacter
                self.character = CatMegaCharacter(config, pack)
            elif (pack / 'animation.json').is_file():
                from sprite_character import SpriteCharacter
                self.character = SpriteCharacter(pygame, pack)
            else:
                self.character = PlaceholderCharacter()
        self.mirror, self.rotate = config.mirror, config.rotate_180

    def events(self):
        pygame = self.pygame
        actions = []
        for event in pygame.event.get():
            if event.type == pygame.QUIT:
                actions.append('quit')
            elif event.type == pygame.KEYDOWN:
                if event.key == pygame.K_ESCAPE:
                    actions.append('quit')
                else:
                    actions.append(pygame.key.name(event.key))
        return actions

    def render(self, companion, now, safety_reason):
        pygame = self.pygame
        self.canvas.fill(BLACK)
        self.character.draw(pygame, self.canvas, companion, now)
        label = companion.state.value
        if companion.timer.deadline is not None or companion.timer.paused_remaining is not None:
            remaining = int(math.ceil(companion.timer.remaining(now)))
            label += f'  {remaining // 60:02}:{remaining % 60:02}'
            if companion.timer.paused_remaining is not None:
                label += ' PAUSED'
        if not getattr(self.character, 'cat_only', False):
            self.canvas.blit(self.font.render(label, True, CYAN), (18, 14))
            if safety_reason:
                self.canvas.blit(self.font.render('STOP: ' + safety_reason, True, PINK), (18, self.config.height - 28))
        image = self.canvas
        if self.mirror:
            image = pygame.transform.flip(image, True, False)
        if self.rotate:
            image = pygame.transform.rotate(image, 180)
        self.screen.fill(BLACK)
        self.screen.blit(image, (self.config.offset_x, self.config.offset_y))
        pygame.display.flip()

    def close(self):
        # Closing only the LED window must not shut down the robot speaker mixer.
        self.pygame.display.quit()
        self.pygame.font.quit()
