"""Adapter for the existing HDMI display; the web UI never renders these frames."""
from pathlib import Path

from .catmega_assets import load_catmega_assets, load_avatar_animations
from .avatars import DEFAULT_AVATAR
from .cat_effects import CatEffects, GREEN
from .pet_animation import PetAnimationBehavior
from .display_overlays import DisplayNotifications, OverlayRenderer


class CatMegaCharacter:
    cat_only = True  # Suppress legacy labels; this adapter owns the allowed overlays.

    def __init__(self, config, root):
        self.assets = load_catmega_assets(Path(root))
        self.behavior = PetAnimationBehavior(self.assets.animations,
                                            inactivity_seconds=config.sleep_seconds)
        # These states share overlays, not separate cat artwork. Keep the selected
        # cat underneath waiting text and confetti; reserve box/sleep for their own poses.
        self.behavior.waiting_animation = 'idle'
        self.default_celebration_choices = tuple(name for name in ('dance','excited')
                                                 if name in self.assets.animations) or ('idle',)
        self.behavior.celebration_choices = self.default_celebration_choices
        self.previous_time = None
        self.previous_sessions = None
        self.previous_state = None
        self.notifications = DisplayNotifications()
        self.overlay_renderer = OverlayRenderer()
        self.effects = CatEffects()
        self.task_xp, self.habit_xp = config.task_xp, config.habit_xp
        self.avatar_id = DEFAULT_AVATAR
        self.avatar_clips = {DEFAULT_AVATAR: {name:clip for name,clip in self.assets.animations.items()
                                            if name in ('idle','sitting','approach')}}

    def equip_avatar(self, avatar_id):
        """Called on the display thread; keep behavior state and unaffected clips intact."""
        if avatar_id == self.avatar_id:
            return
        if avatar_id not in self.avatar_clips:
            self.avatar_clips[avatar_id] = load_avatar_animations(
                avatar_id, idle_fps=self.assets.animations['idle'].fps,
                movement_fps=self.assets.animations.get('approach',self.assets.animations['idle']).fps,
                sitting_fps=self.assets.animations['sitting'].fps)
        clips = self.avatar_clips[avatar_id]
        self.assets.animations.update(clips)
        manager = self.behavior.manager
        manager.animations.update(clips)
        self.behavior.celebration_choices = self.default_celebration_choices if avatar_id == DEFAULT_AVATAR else ('idle',)
        if manager.name in clips:
            manager.play(manager.name,restart=True)
        elif self.behavior.celebrating and manager.name not in self.behavior.celebration_choices:
            manager.play(self.behavior.celebration_choices[0],restart=True)
        self.avatar_id = avatar_id

    def earned_xp(self, amount, *, now=None):
        self.notifications.earned_xp(amount,now=now)

    def level_up(self, level, *, now=None):
        self.notifications.level_up(level,now=now)

    def completion(self, kind='task', *, xp=None, new_level=None, now=None):
        """Task/habit rewards show text only; focus completion keeps its celebration.

        Actual reward/level calculations belong to the dashboard, not the renderer.
        xp can override the configured demonstration task/habit reward amounts.
        """
        if kind not in ('task','habit','focus'):
            raise ValueError('Completion kind must be task, habit or focus')
        if kind in ('task','habit'):
            amount = (self.task_xp if kind == 'task' else self.habit_xp) if xp is None else xp
            self.earned_xp(amount,now=now)
        else:
            self.behavior.set_sleeping(False)  # never doze off mid-celebration (night hours)
            self.behavior.completion(kind)
            if xp is not None:
                self.earned_xp(xp,now=now)
        if new_level is not None:
            self.level_up(new_level,now=now)

    def draw(self, pygame, surface, companion, now):
        self.equip_avatar(companion.avatar_id)
        dt = 0 if self.previous_time is None else max(0, now-self.previous_time)
        self.previous_time = now
        state = companion.state.value
        self.behavior.set_focus(state == 'focus')
        self.behavior.set_waiting(state == 'waiting')
        if companion.person_present:
            self.behavior.activity()
        # The companion state machine owns sleep (presence/inactivity); never let the clock
        # (night hours) put the cat to sleep during a late-night focus session or greeting.
        if state != self.previous_state:
            self.behavior.set_sleeping(state == 'sleeping')
            if state != 'sleeping':
                self.behavior.activity()
        self.previous_state = state
        if self.previous_sessions is not None and companion.sessions > self.previous_sessions:
            self.completion('focus')
        self.previous_sessions = companion.sessions
        series = getattr(companion, 'series_completed', 0)
        if getattr(self, 'previous_series', None) is not None and series > self.previous_series:
            self.completion('focus')                 # whole repeated series done: celebrate again
        self.previous_series = series
        self.behavior.set_approaching(companion.approaching and state != 'sleeping' and (state != 'focus' or companion.phone_check_in))
        self.behavior.update(dt)
        scale = max(1,min(surface.get_width()//64,(surface.get_height()-72)//64))
        center = surface.get_rect().center
        center = (center[0], center[1] + self.effects.offset(companion, now))
        cat_rect = self.behavior.draw(surface, scale=scale, center=center)
        self.effects.draw(pygame, surface, companion, now, cat_rect)
        self.overlay_renderer.draw(surface,self.notifications,now=now,cat_rect=cat_rect,
                                   focus_active=state in ('focus','break'),remaining=companion.timer.remaining(now),
                                   countdown_color=GREEN if state == 'break' else (228,238,228))
