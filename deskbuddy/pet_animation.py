"""Natural cat animation selection, independent of hardware and productivity logic.

Focus is a background flag selecting natural poses, not a working scene. Only
asset-backed clips are selected. Changes wait for the current cycle to finish.
"""
from datetime import datetime
import logging
import math
import random

from .sprite_animation import AnimationManager

log = logging.getLogger(__name__)


class PetAnimationBehavior:
    def __init__(self, animations, *, rng=None, hold_seconds=(7, 14),
                 inactivity_seconds=300, night_start=22, night_end=7,
                 celebration_seconds=3):
        required = {'idle', 'sitting', 'sleeping', 'box'}
        if not required.issubset(animations):
            raise ValueError(f'Missing required clips: {sorted(required-set(animations))}')
        if (len(hold_seconds) != 2 or any(isinstance(v, bool) or not isinstance(v, (int,float))
                or not math.isfinite(v) or v <= 0 for v in hold_seconds)
                or hold_seconds[0] > hold_seconds[1]):
            raise ValueError('Hold interval must be two positive finite seconds, minimum <= maximum')
        for name, value in (('inactivity_seconds', inactivity_seconds), ('celebration_seconds', celebration_seconds)):
            if isinstance(value, bool) or not isinstance(value, (int,float)) or not math.isfinite(value) or value <= 0:
                raise ValueError(f'{name} must be positive and finite')
        if (night_start is None) != (night_end is None):
            raise ValueError('Disable nighttime with both night hours set to None')
        if night_start is not None and (type(night_start) is not int or type(night_end) is not int
                or not 0 <= night_start <= 23 or not 0 <= night_end <= 23 or night_start == night_end):
            raise ValueError('Night hours must be distinct integers from 0 to 23')
        self.manager = AnimationManager(animations)
        self.rng = rng if rng is not None else random.Random()
        self.hold_seconds = hold_seconds
        self.inactivity_seconds = inactivity_seconds
        self.night_start, self.night_end = night_start, night_end
        self.celebration_seconds = celebration_seconds
        self.elapsed = self.last_activity = 0.0
        self.focus_active = False
        self.waiting_active = False   # companion WAITING (user left the desk): cat sits in its box
        self.waiting_animation = 'box'  # the integrated display can keep the equipped cat visible instead
        self.approaching = False
        self.sleep_override = None
        self.celebrating = False
        self.pending_celebration = False
        self.celebrate_until = 0.0
        self.celebration_choices = tuple(name for name in ('dance','excited') if name in animations) or ('box',)
        self.last_celebration = None
        self.switch_after = self._next_hold()
        self.paused = False
        # Completion clips never enter the ambient pools. Missing poses are
        # omitted rather than relabeling an unrelated sprite as waiting/licking.
        normal_weights = {'idle':75,'sitting':20,'box':5,'waiting':5,'licking':3,
                          'chilling':3,'box1':2,'box2':2}
        self.choices = tuple(name for name in normal_weights if name in animations)
        self.weights = tuple(normal_weights[name] for name in self.choices)
        focus_weights = {'waiting':40,'licking':20,'chilling':25,'box1':6,'box2':6,'box':3}
        focus_poses = tuple(name for name in focus_weights if name in animations)
        if any(name != 'box' for name in focus_poses):
            self.focus_choices = focus_poses
            self.focus_weights = tuple(focus_weights[name] for name in focus_poses)
        else:
            self.focus_choices,self.focus_weights = self.choices,self.weights

    def _next_hold(self):
        return self.elapsed + self.rng.uniform(*self.hold_seconds)

    @property
    def animation_name(self):
        return self.manager.name

    @property
    def mode(self):
        if self.approaching:
            return 'approaching'
        if self.animation_name == 'sleeping':
            return 'sleeping'
        if self.celebrating:
            return 'celebrating'
        if self.waiting_active:
            return 'waiting'
        return 'focus' if self.focus_active else 'normal'

    def set_waiting(self, active):
        """While the user is away use the configured waiting pose the whole time (not mixed with idle
        poses). Switches at once, like set_approaching, so the screen matches the state."""
        active = bool(active) and 'box' in self.manager.animations
        if active == self.waiting_active:
            return
        self.waiting_active = active
        if self.animation_name != 'sleeping' and not self.approaching and not self.celebrating:
            self._play(self.waiting_animation if active else 'idle')
            self.switch_after = self._next_hold()

    def set_focus(self, active):
        if type(active) is not bool:
            raise ValueError('Focus must be a boolean')
        self.focus_active = active
        if active:
            self.activity()

    def activity(self):
        """Call on a user interaction/presence event; never restarts a clip."""
        self.last_activity = self.elapsed

    def set_approaching(self, active):
        """Override ambient poses only during actual forward following movement."""
        active = bool(active) and 'approach' in self.manager.animations
        if active == self.approaching:
            return
        self.approaching = active
        self.celebrating = False
        self._play('approach' if active else 'idle')
        self.activity()
        self.switch_after = self._next_hold()

    def completion(self, kind='task'):
        if kind not in ('task', 'habit', 'focus'):
            raise ValueError('Completion kind must be task, habit or focus')
        self.activity()
        if kind == 'focus':
            self.focus_active = False
        # Coalesce bursts instead of creating an ever-growing animation queue.
        self.pending_celebration = True

    def set_sleeping(self, value):
        """True/False forces sleep/wake; None restores automatic sleep policy."""
        if value is not None and type(value) is not bool:
            raise ValueError('Sleep override must be True, False or None')
        self.sleep_override = value
        if value is False:
            self.activity()

    def _wants_sleep(self, hour):
        if self.sleep_override is not None:
            return self.sleep_override
        night = False
        if self.night_start is not None:
            night = (hour >= self.night_start or hour < self.night_end) if self.night_start > self.night_end else self.night_start <= hour < self.night_end
        inactive = not self.focus_active and self.elapsed-self.last_activity >= self.inactivity_seconds
        return night or inactive

    def _play(self, name):
        previous = self.animation_name
        self.manager.play(name, restart=True, loop=True)
        if previous != name:
            log.info('Pet animation %s -> %s (mode=%s)', previous, name, self.mode)

    def _boundary(self, hour):
        if self._wants_sleep(hour):
            if self.animation_name != 'sleeping':
                self._play('sleeping')
            self.celebrating = False
            return
        if self.animation_name == 'sleeping':
            self._play('idle')
            self.switch_after = self._next_hold()
        if self.pending_celebration and not self.celebrating:
            self.pending_celebration = False
            self.celebrating = True
            self.celebrate_until = self.elapsed + self.celebration_seconds
            choices = [name for name in self.celebration_choices if name != self.last_celebration] or self.celebration_choices
            selected = self.rng.choice(choices)
            self.last_celebration = selected
            self._play(selected)
            return
        if self.celebrating:
            if self.elapsed + 1e-9 >= self.celebrate_until:
                self.celebrating = False
                self._play('idle')
                self.switch_after = self._next_hold()
            return
        if self.waiting_active:
            if self.animation_name != self.waiting_animation:
                self._play(self.waiting_animation)
            return
        if self.elapsed + 1e-9 >= self.switch_after:
            choices,weights = (self.focus_choices,self.focus_weights) if self.focus_active else (self.choices,self.weights)
            name = self.rng.choices(choices, weights=weights, k=1)[0]
            self._play(name)
            self.switch_after = self._next_hold()

    def update(self, dt, *, hour=None):
        if isinstance(dt, bool) or not isinstance(dt, (int,float)) or not math.isfinite(dt) or dt < 0:
            raise ValueError('Delta time must be finite, nonnegative seconds')
        if hour is None:
            hour = datetime.now().hour
        if type(hour) is not int or not 0 <= hour <= 23:
            raise ValueError('Hour must be an integer from 0 to 23')
        if self.paused:
            return
        if self.approaching:
            self.manager.update(dt)
            self.elapsed += dt
            self.activity()
            return
        until_boundary = max(0, self.manager.player.clip.duration-self.manager.player.elapsed)
        if dt + 1e-12 < until_boundary:
            self.manager.update(dt)
            self.elapsed += dt
            return
        self.manager.update(until_boundary)
        self.manager.player.elapsed = 0.0  # exact cycle boundary despite float roundoff
        self.elapsed += until_boundary
        self._boundary(hour)
        remainder = max(0, dt-until_boundary)
        self.manager.update(remainder)
        self.elapsed += remainder
        # At most one selection per update, even after a long pause: never replay
        # a backlog of random behaviours or iterate through thousands of frames.

    def draw(self, surface, *, scale=4, mirror=False, center=None):
        return self.manager.draw(surface, scale=scale, mirror=mirror, center=center,
                                 center_visible=True)
