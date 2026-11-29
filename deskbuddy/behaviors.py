"""Companion state and animation events; no GPIO, audio, or display dependencies.

Use cases (One Pager):
  Greeting          SLEEPING/WAITING + person arrives (camera or proximity) -> GREETING -> IDLE
  Focus companion   start focus (web app / F key) -> FOCUS with a calm studying animation
  Session complete  focus timer ends -> CELEBRATION (special animation + sound)
  Break reminder    -> BREAK: reminder animation + repeating sound until acknowledged
                    (double tap or web button), for at most break_alert_seconds
  Presence          person gone away_seconds while IDLE -> WAITING; returns -> "welcome back"
  Idle / sleep      no activity for sleep_seconds -> SLEEPING
  Tap               1 tap = happy, 2 taps = excited (or acknowledge), 3 = purr; waking = surprised
                    (4+ taps are handled by the app: show the phone address on screen)
"""
from enum import Enum
import logging
from .timer import Countdown

log = logging.getLogger(__name__)


class State(str, Enum):
    SLEEPING = 'sleeping'
    GREETING = 'greeting'
    IDLE = 'idle'
    FOCUS = 'focus'
    BREAK = 'break'
    CELEBRATION = 'celebration'
    WAITING = 'waiting'  # appended last: number keys 1-6 keep their original meaning


class Companion:
    REACTION_SECONDS = 1.5

    def __init__(self, config, now):
        self.config = config
        self.state = State.SLEEPING
        self.entered = self.last_activity = now
        self.person_present = False
        self.phone_check_in = False
        self.approaching = False  # Set from actual motor output by the controller.
        self.absent_since = now
        self.timer = Countdown()
        # Repeated focus: round `cycle` of `cycles`. After each break the next focus round starts by
        # itself; after the LAST break of a repeated series the cat celebrates, then goes idle.
        self.cycle, self.cycles = 0, 1
        self.cycle_focus_seconds = config.focus_seconds
        self.cycle_break_seconds = config.break_seconds
        self.series_completed = 0     # finished repeated series (the display celebrates on change)
        self._next_round = False
        self.sessions = 0
        self.react_until = 0.0
        self.reaction = None  # happy / surprised / excited / notice, shown while now < react_until
        self.greeting_kind = 'hello'
        self.celebrate_then_break = False
        self.alert_until = 0.0
        self.next_alert = 0.0
        self.sounds = []

    def transition(self, state, now):
        state = State(state)
        if self.state == state:
            return
        log.info('State %s -> %s', self.state.value, state.value)
        previous = self.state
        self.state, self.entered = state, now
        if state != State.WAITING:   # waiting is not activity: keep counting toward sleep
            self.last_activity = now
        self.timer.cancel()
        self.alert_until = 0.0
        if state != State.CELEBRATION:
            self.celebrate_then_break = False
        if state == State.FOCUS and not self._next_round:
            self.cycle, self.cycles = 1, self.config.focus_repeats      # a new focus series
            self.cycle_focus_seconds = self.config.focus_seconds
            self.cycle_break_seconds = self.config.break_seconds
            if self.config.focus_goal_seconds:
                import math
                self.cycles = math.ceil(self.config.focus_goal_seconds / (self.cycle_focus_seconds + self.cycle_break_seconds))
        elif state not in (State.FOCUS, State.BREAK, State.CELEBRATION):
            self.cycle, self.cycles = 0, 1                              # reset / idle: series over
        self._next_round = False
        if state == State.FOCUS:
            self.timer.start(self.cycle_focus_seconds, now)
        elif state == State.BREAK:
            self.timer.start(self.cycle_break_seconds if self.cycle else self.config.break_seconds, now)
            self.alert_until = now + self.config.break_alert_seconds
            self.next_alert = now + self.config.break_alert_interval
        elif state == State.IDLE and previous == State.BREAK:
            self.sounds.append('break_over')
        sound = {State.GREETING: 'greeting', State.BREAK: 'break_alert',
                 State.CELEBRATION: 'celebration'}.get(state)
        if sound:
            self.sounds.append(sound)

    def react(self, kind, now, seconds=None):
        self.reaction = kind
        self.react_until = now + (self.REACTION_SECONDS if seconds is None else seconds)

    def alert_active(self, now):
        return self.state == State.BREAK and self.timer.paused_remaining is None and now < self.alert_until

    def acknowledge(self, now):
        """Stop the break reminder. Returns True if a reminder was active."""
        self.last_activity = now
        if self.alert_active(now):
            self.alert_until = 0.0
            self.react('happy', now)
            self.sounds.append('purr')
            return True
        return False

    def wake(self, now):
        """Wake a sleeping cat with a hello (tap, or the robot Stop/Start buttons on the website).
        At startup the cat sleeps until a person, a tap or one of these wakes it."""
        if self.state != State.SLEEPING:
            return False
        self.last_activity = now
        self.greeting_kind = 'hello'
        self.transition(State.GREETING, now)
        return True

    def tap(self, count, now):
        """A finished group of `count` taps. Returns a short description for the activity feed."""
        self.last_activity = now
        if self.state == State.SLEEPING:
            self.react('surprised', now)
            self.sounds.append('surprised')
            self.wake(now)
            return 'Tap woke the cat up.'
        # The break alert sound shakes the board and briefly mutes the tap sensor, so one tap of a
        # double tap is often lost or split: accept 2 or 3 taps to acknowledge while it is ringing.
        if count in (2, 3) and self.acknowledge(now):
            return f'{"Double" if count == 2 else "Triple"} tap: break reminder acknowledged. Enjoy your break!'
        if count == 1:
            self.react('happy', now)
            self.sounds.append('tap')
            return 'Tap: happy cat.'
        if count == 2:
            self.react('excited', now)
            self.sounds.append('excited')
            return 'Double tap: excited cat.'
        self.react('happy', now, 2.5)
        self.sounds.append('purr')
        return f'{count} taps: purring.'

    def interact(self, action, now):
        self.last_activity = now
        if action == 'tap':
            self.tap(1, now)
        elif action == 'focus':
            self.transition(State.FOCUS, now)
        elif action in State._value2member_map_:
            self.transition(State(action), now)

    def update(self, detected, now):
        if detected:
            self.last_activity = now
            self.absent_since = None
        elif self.absent_since is None:
            self.absent_since = now
        if detected and not self.person_present and self.state in (State.SLEEPING, State.WAITING):
            self.greeting_kind = 'welcome back' if self.state == State.WAITING else 'hello'
            self.transition(State.GREETING, now)
        self.person_present = detected
        if self.alert_active(now) and now >= self.next_alert:
            self.sounds.append('break_alert')
            self.next_alert = now + self.config.break_alert_interval
        if self.state == State.GREETING and now - self.entered >= self.config.greeting_seconds:
            self.transition(State.IDLE, now)
        elif self.state == State.FOCUS and self.timer.expired(now):
            self.sessions += 1
            self.transition(State.CELEBRATION, now)
            self.celebrate_then_break = True
        elif self.state == State.CELEBRATION and now - self.entered >= self.config.celebration_seconds:
            self.transition(State.BREAK if self.celebrate_then_break else State.IDLE, now)
        elif self.state == State.BREAK and self.timer.expired(now):
            if 0 < self.cycle < self.cycles:
                self.cycle += 1                       # next round of a repeated series
                self._next_round = True
                self.transition(State.FOCUS, now)
            elif self.cycle and self.cycles > 1:
                self.series_completed += 1            # last break of the series: celebrate, then idle
                self.transition(State.CELEBRATION, now)
            else:
                self.transition(State.IDLE, now)
        elif self.state in (State.IDLE, State.WAITING) and now - self.last_activity >= self.config.sleep_seconds:
            self.transition(State.SLEEPING, now)
        elif (self.state == State.IDLE and not detected and self.absent_since is not None
              and now - max(self.absent_since, self.entered, self.last_activity) >= self.config.away_seconds):
            self.transition(State.WAITING, now)

    def drain_sounds(self):
        result, self.sounds = self.sounds, []
        return result
