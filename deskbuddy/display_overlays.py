"""Small LED text overlays. Notification deadlines never touch animation time.

The countdown reads the host's existing focus timer; this module does not run a
second focus timer or calculate/persist XP and levels.
"""
import math
import time


def _now(value):
    value = time.monotonic() if value is None else value
    if isinstance(value,bool) or not isinstance(value,(int,float)) or not math.isfinite(value):
        raise ValueError('Overlay timestamps must be finite seconds')
    return value


def _positive_integer(value, name):
    if type(value) is not int or not 1 <= value <= 1_000_000:
        raise ValueError(f'{name} must be an integer from 1 to 1000000')
    return value


class DisplayNotifications:
    def __init__(self):
        self.xp = 0
        self.xp_until = 0.0
        self.level = None
        self.level_until = 0.0

    def earned_xp(self, amount, *, now=None):
        amount = _positive_integer(amount,'Earned XP')
        now = _now(now)
        # Coalesce simultaneous rewards; no unbounded popup queue.
        self.xp = self.xp + amount if now < self.xp_until else amount
        self.xp_until = now + 2.0

    def level_up(self, level, *, now=None):
        level = _positive_integer(level,'New level')
        now = _now(now)
        self.level, self.level_until = level, now + 3.0

    def visible(self, *, now=None):
        now = _now(now)
        return {'xp':f'+{self.xp} XP' if now < self.xp_until else None,
                'level':f'LEVEL UP!  Lv. {self.level}' if self.level is not None and now < self.level_until else None}


def focus_countdown(active, remaining):
    """Ceil to the next whole second so the first frame starts at e.g. 25:00."""
    if not active or remaining is None:
        return None
    if isinstance(remaining,bool) or not isinstance(remaining,(int,float)) or not math.isfinite(remaining) or remaining <= 0:
        return None
    seconds = math.ceil(remaining)
    return f'{seconds//60:02}:{seconds%60:02}'


class OverlayRenderer:
    def __init__(self):
        self.fonts = {}
        self.cache = {}  # exactly three slots; countdown history never accumulates
        self.last_rects = {}

    def _text(self, pygame, key, text, size, color, max_width):
        signature = (text,size,color,max_width)
        cached = self.cache.get(key)
        if cached is not None and cached[0] == signature:
            return cached[1]
        if size not in self.fonts:
            self.fonts[size] = pygame.font.Font(None,size)
        image = self.fonts[size].render(text,False,color)
        if image.get_width() > max_width:
            # Extreme XP/level values still fit small screens; nearest neighbour.
            height = max(1,round(image.get_height()*max_width/image.get_width()))
            image = pygame.transform.scale(image,(max_width,height))
        self.cache[key] = (signature,image)
        return image

    def draw(self, surface, notifications, *, now, cat_rect, focus_active=False, remaining=None,
             countdown_color=(228,238,228)):
        import pygame  # notification state itself works without Pygame installed
        if not pygame.font.get_init():
            pygame.font.init()
        width,height = surface.get_size()
        margin = max(8,round(min(width,height)*.03))
        size = max(22,min(38,round(height*.063)))
        self.last_rects = {}
        countdown = focus_countdown(focus_active,remaining)
        if countdown:
            countdown_size = max(42,min(88,round(height*.16)))
            image = self._text(pygame,'focus',countdown,countdown_size,countdown_color,width//3)
            rect = image.get_rect(topright=(width-margin,margin))
            surface.blit(image,rect)
            self.last_rects['focus'] = rect
        visible = notifications.visible(now=now)
        messages = []
        for key,color in [('level',(186,232,164)),('xp',(255,222,155))]:
            if visible[key]:
                image = self._text(pygame,key,visible[key],size,color,width-2*margin)
                messages.append((key,image))
        total_height = sum(image.get_height() for _,image in messages) + max(0,len(messages)-1)*4
        y = max(4,cat_rect.top-total_height-8)
        for key,image in messages:
            rect = image.get_rect(midtop=(cat_rect.centerx,y))
            surface.blit(image,rect)
            self.last_rects[key] = rect
            y = rect.bottom+4
        return self.last_rects.copy()
