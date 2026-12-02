"""Pixel-art effects drawn around the CatMega cat so each use case looks different.

The free sprite pack only has idle / sitting / sleeping / box clips, so the use-case
animations are layered on top procedurally (effects share the front-facing cat display):

  greeting     hop + "Hi!" / "Welcome back!" bubble + sparkles
  focus        cat studies a book whose pages turn every few seconds
  celebration  bouncing + confetti + "Session complete!"
  break        blinking "!" and "Break time!" reminder, then a calm stretch hint
  waiting      floating "?" and "..." while the user is away
  reactions    happy = hearts, surprised = "!" + jump, excited = stars + fast bounce
"""
import math

WHITE = (240, 248, 255)
PINK = (255, 120, 185)
CYAN = (105, 235, 255)
YELLOW = (255, 225, 110)
GREEN = (140, 240, 150)
ORANGE = (255, 165, 80)
BROWN = (170, 110, 70)
PAPER = (245, 235, 210)
INK = (90, 90, 120)
CONFETTI = (PINK, CYAN, YELLOW, GREEN, ORANGE)


def _rand(i, salt=0):
    """Deterministic 0..1 pseudo-random value (no state, stable between frames)."""
    x = math.sin(i * 12.9898 + salt * 78.233) * 43758.5453
    return x - math.floor(x)


class CatEffects:
    def __init__(self):
        self.fonts = {}

    def font(self, pygame, size):
        if size not in self.fonts:
            self.fonts[size] = pygame.font.Font(None, size)
        return self.fonts[size]

    # ------------------------------------------------------------ motion
    def offset(self, companion, now):
        """Vertical offset (pixels, negative = up) applied to the cat this frame."""
        state = companion.state.value
        reacting = now < companion.react_until
        t = now - companion.entered
        if reacting and companion.reaction == 'surprised':
            return -round(18 * max(0.0, math.sin(min(math.pi, (now - (companion.react_until - 1.5)) * 6))))
        if reacting and companion.reaction == 'excited':
            return -round(abs(math.sin(now * 14)) * 12)
        if reacting and companion.reaction == 'happy':
            return -round(abs(math.sin(now * 7)) * 6)
        if state == 'greeting':
            return -round(abs(math.sin(t * 7)) * 16)
        if state == 'celebration':
            return -round(abs(math.sin(t * 9)) * 14)
        if state == 'break' and (companion.alert_active(now) or getattr(companion, 'focus_pending', False)):
            return -round(abs(math.sin(now * 10)) * 6)       # bouncing: waiting for the user's double tap
        return 0

    # ------------------------------------------------------------ drawing helpers
    def bubble(self, pygame, surface, text, cat_rect, color=WHITE, size=None):
        w, h = surface.get_size()
        size = size or max(24, min(48, h // 9))
        image = self.font(pygame, size).render(text, False, color)
        pad = max(4, size // 4)
        box = pygame.Rect(0, 0, image.get_width() + 2 * pad, image.get_height() + 2 * pad)
        box.midbottom = (cat_rect.centerx, max(box.height + 2, cat_rect.top - 6))
        box.clamp_ip(surface.get_rect())
        pygame.draw.rect(surface, (15, 15, 28), box)
        pygame.draw.rect(surface, color, box, 2)
        tail = [(box.centerx - 6, box.bottom - 1), (box.centerx + 6, box.bottom - 1), (box.centerx, box.bottom + 7)]
        pygame.draw.polygon(surface, (15, 15, 28), tail)
        pygame.draw.lines(surface, color, False, [tail[0], tail[2], tail[1]], 2)
        surface.blit(image, image.get_rect(center=box.center))
        return box

    def label(self, pygame, surface, text, center, color, size):
        image = self.font(pygame, size).render(text, False, color)
        surface.blit(image, image.get_rect(center=center))

    def heart(self, pygame, surface, x, y, s, color=PINK):
        pygame.draw.circle(surface, color, (x - s // 2, y), s // 2 + 1)
        pygame.draw.circle(surface, color, (x + s // 2, y), s // 2 + 1)
        pygame.draw.polygon(surface, color, [(x - s - 1, y + 1), (x + s + 1, y + 1), (x, y + s + 3)])

    def star(self, pygame, surface, x, y, r, color=YELLOW):
        points = []
        for i in range(10):
            a = -math.pi / 2 + i * math.pi / 5
            rr = r if i % 2 == 0 else r * 0.45
            points.append((x + rr * math.cos(a), y + rr * math.sin(a)))
        pygame.draw.polygon(surface, color, points)

    def sparkle(self, pygame, surface, x, y, r, color=CYAN):
        pygame.draw.line(surface, color, (x - r, y), (x + r, y), 2)
        pygame.draw.line(surface, color, (x, y - r), (x, y + r), 2)

    def book(self, pygame, surface, cat_rect, now, unit):
        """Open book in front of the cat; a page turns every 4 s."""
        w, h = 10 * unit, 6 * unit
        rect = pygame.Rect(0, 0, w, h)
        rect.midbottom = (cat_rect.centerx, cat_rect.bottom + unit)
        pygame.draw.rect(surface, BROWN, rect.inflate(unit, unit))
        left = pygame.Rect(rect.left, rect.top, w // 2, h)
        right = pygame.Rect(rect.centerx, rect.top, w // 2, h)
        pygame.draw.rect(surface, PAPER, left)
        pygame.draw.rect(surface, PAPER, right)
        for page in (left, right):
            for i in range(1, 4):
                y = page.top + i * h // 4
                pygame.draw.line(surface, INK, (page.left + unit, y), (page.right - unit, y), 1)
        phase = (now % 4.0) / 0.6  # page flip takes 0.6 s of every 4 s
        if phase < 1:
            flip_w = max(1, round((w // 2) * abs(math.cos(phase * math.pi))))
            page = pygame.Rect(0, rect.top - round(math.sin(phase * math.pi) * unit), flip_w, h)
            if phase < 0.5:
                page.left = rect.centerx
            else:
                page.right = rect.centerx
            pygame.draw.rect(surface, WHITE, page)
            pygame.draw.rect(surface, INK, page, 1)
        pygame.draw.line(surface, BROWN, (rect.centerx, rect.top), (rect.centerx, rect.bottom), 2)

    # ------------------------------------------------------------ main
    def draw(self, pygame, surface, companion, now, cat_rect):
        state = companion.state.value
        t = now - companion.entered
        width, height = surface.get_size()
        unit = max(2, cat_rect.width // 32)
        small = max(22, min(38, height // 11))

        if state == 'greeting':
            text = 'Welcome back!' if companion.greeting_kind == 'welcome back' else 'Welcome to DeskBuddy!'
            self.bubble(pygame, surface, text, cat_rect, CYAN, size=max(20, min(32, height // 12)))
            for i in range(4):
                a = t * 3 + i * math.pi / 2
                self.sparkle(pygame, surface, round(cat_rect.centerx + math.cos(a) * cat_rect.width * .6),
                             round(cat_rect.centery + math.sin(a) * cat_rect.height * .45), unit * 2)
        elif state == 'focus' and not (companion.phone_check_in and companion.approaching):
            self.book(pygame, surface, cat_rect, now, unit)
        elif state == 'celebration':
            for i in range(28):
                x = (_rand(i) * width + math.sin(now * 2 + i) * 10) % width
                y = (_rand(i, 1) * height + t * (60 + 80 * _rand(i, 2))) % height
                pygame.draw.rect(surface, CONFETTI[i % len(CONFETTI)], (round(x), round(y), unit * 2, unit))
            self.bubble(pygame, surface, 'Session complete!', cat_rect, YELLOW)
            self.star(pygame, surface, cat_rect.left - unit * 4, cat_rect.centery, unit * 4)
            self.star(pygame, surface, cat_rect.right + unit * 4, cat_rect.centery, unit * 4)
        elif state == 'break':
            if getattr(companion, 'focus_pending', False):
                # Break over, next focus round waits for the user (the meow cue repeats): say so here
                # too, not only on the website (2026-12-01).
                if now % 0.8 < 0.5:
                    self.label(pygame, surface, '!', (cat_rect.right + unit * 3, cat_rect.top + unit * 4), CYAN,
                               max(40, height // 5))
                self.bubble(pygame, surface, 'Break over!', cat_rect, CYAN)
                self.label(pygame, surface, 'tap once to start focus', (width // 2, height - small), WHITE, small)
            elif companion.alert_active(now):
                if now % 0.8 < 0.5:
                    self.label(pygame, surface, '!', (cat_rect.right + unit * 3, cat_rect.top + unit * 4), ORANGE,
                               max(40, height // 5))
                self.bubble(pygame, surface, 'Break time!', cat_rect, ORANGE)
                self.label(pygame, surface, 'tap once to start break', (width // 2, height - small), WHITE, small)
            else:
                self.bubble(pygame, surface, 'Stretch & rest your eyes', cat_rect, GREEN)
        elif state == 'waiting':
            dy = round(math.sin(now * 2) * unit * 2)
            self.label(pygame, surface, '?', (cat_rect.right, cat_rect.top + dy), CYAN, max(36, height // 7))
            self.bubble(pygame, surface, 'waiting' + '.' * (1 + int(now * 2) % 3) + ' ' * (2 - int(now * 2) % 3),
                        cat_rect, WHITE)

        if now < companion.react_until:
            kind = companion.reaction
            age = 1.5 - (companion.react_until - now)
            if kind == 'happy':
                for i in range(3):
                    rise = ((age * 50 + i * 25) % 70)
                    self.heart(pygame, surface, round(cat_rect.centerx + (i - 1) * cat_rect.width * .35),
                               round(cat_rect.top - rise + unit * 6), unit * 2)
            elif kind == 'surprised':
                self.label(pygame, surface, '!', (cat_rect.right + unit * 2, cat_rect.top + unit * 6), YELLOW,
                           max(40, height // 5))
            elif kind == 'excited':
                for i in range(6):
                    a = i * math.pi / 3 + now * 4
                    r = cat_rect.width * (.55 + .1 * math.sin(now * 10))
                    self.star(pygame, surface, round(cat_rect.centerx + math.cos(a) * r),
                              round(cat_rect.centery + math.sin(a) * r * .8), unit * 3,
                              CONFETTI[i % len(CONFETTI)])
            elif kind == 'notice':
                self.bubble(pygame, surface, getattr(companion, 'reaction_message', None) or 'Still there?',
                            cat_rect, YELLOW)
