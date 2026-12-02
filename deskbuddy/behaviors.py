"""Companion state and animation events; no GPIO, audio, or display dependencies.

Use cases (One Pager):
  Greeting          SLEEPING/WAITING + person arrives (camera or proximity) -> GREETING -> IDLE
  Focus companion   start focus (web app / F key) -> FOCUS with a calm studying animation
  Session complete  focus timer ends -> CELEBRATION (special animation + sound)
  Break reminder    focus over -> BREAK waits (timer not running) with a repeating cue until the
                    user taps (1-3 taps) or presses Start break; then the break timer runs.
                    Break over with rounds left -> waits the same way for a tap to start focus.
  Presence          person gone away_seconds while IDLE -> WAITING; returns -> "welcome back"
  Idle / sleep      no activity for sleep_seconds -> SLEEPING
  Tap               At session boundaries one tap acknowledges and stays silent; otherwise 1 = happy,
                    2 = excited, 3 = purr; waking = surprised
                    (4+ taps are handled by the app: show the phone address on screen)
"""
from enum import Enum
import logging
import uuid
from collections import deque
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
    READY_CUE_SECONDS = 10   # 'time to focus' meow repeats this often until the user taps
    BREAK_CUE_FAST = 3.0     # 'break time' cue spacing for the first break_alert_seconds

    def __init__(self, config, now):
        self.config = config
        self.avatar_id = "mochi"
        self.reward_phase_id = None
        self.next_break_reward_id = None
        self.reward_events = deque()
        self.state = State.SLEEPING
        self.entered = self.last_activity = now
        self.person_present = False
        self.phone_check_in = False
        self.approaching = False  # Set from actual motor output by the controller.
        self.absent_since = now
        self.timer = Countdown()
        # Repeated focus: round `cycle` of `cycles`. After each break the next focus round waits for
        # the user's tap (focus_pending); after the LAST break the cat celebrates, then goes idle.
        self.cycle, self.cycles = 0, 1
        self.cycle_focus_seconds = config.focus_seconds
        self.cycle_break_seconds = config.break_seconds
        self.series_completed = 0     # finished repeated series (the display celebrates on change)
        self._next_round = False
        # Break over with more rounds to go: wait on the break screen until the user TAPS (or presses
        # the website button) so they know when to lock back in. The cue repeats until then.
        self.focus_pending = False
        self.next_ready_cue = 0.0
        self.focus_pending_since = None
        self.break_pending = False    # focus over: break waits for the user's tap to start
        self._break_after_focus = False
        self.sessions = 0
        self.react_until = 0.0
        self.reaction = None  # happy / surprised / excited / notice, shown while now < react_until
        self.reaction_message = None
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
        if previous == State.FOCUS and self.reward_phase_id:
            self._reward_event('focus_abandon')
        self.reward_phase_id = None
        if state in (State.FOCUS, State.BREAK):
            self.reward_phase_id = (self.next_break_reward_id if state == State.BREAK else None) or uuid.uuid4().hex
        self.next_break_reward_id = None
        self.state, self.entered = state, now
        if state != State.WAITING:   # waiting is not activity: keep counting toward sleep
            self.last_activity = now
        self.timer.cancel()
        self.alert_until = 0.0
        self.focus_pending = False
        self.break_pending = False
        self.focus_pending_since = None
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
            if self._break_after_focus:
                # Focus just ended: wait for a tap to start the break timer. Cues are spaced out
                # (the tap sensor is muted while a sound plays, so a 1.5 s cue drowned out taps).
                self.break_pending = True
                self.next_alert = now + self.BREAK_CUE_FAST
                if self.config.auto_advance_breaks:
                    self.timer.start(self.break_length(), now)
            else:
                self.timer.start(self.break_length(), now)   # break started by the user directly
        elif state == State.IDLE and previous == State.BREAK:
            self.sounds.append('break_over')
        self._break_after_focus = False
        sound = {State.GREETING: 'greeting', State.FOCUS: 'greeting', State.BREAK: 'break_alert',
                 State.CELEBRATION: 'celebration'}.get(state)
        if sound:
            self.sounds.append(sound)

    def _reward_event(self, kind):
        if self.reward_phase_id:
            self.reward_events.append({'id':self.reward_phase_id,'kind':kind,
                                       'seconds':self.timer.total_seconds})
            if kind != 'break_complete':
                self.reward_phase_id = None

    def react(self, kind, now, seconds=None, message=None):
        self.reaction = kind
        self.reaction_message = message
        self.react_until = now + (self.REACTION_SECONDS if seconds is None else seconds)

    def break_length(self):
        return self.cycle_break_seconds if self.cycle else self.config.break_seconds

    def alert_active(self, now):
        """The break is waiting for the user's tap (its timer has not started)."""
        return self.state == State.BREAK and self.break_pending

    def acknowledge(self, now):
        """Tap / website 'Start break': start the waiting break. Returns True if one was waiting."""
        self.last_activity = now
        if not self.alert_active(now):
            return False
        self.break_pending = False
        if self.timer.deadline is None and self.timer.paused_remaining is None:
            self.timer.start(self.break_length(), now)
        self.react('happy', now)
        return True

    def start_next_round(self, now):
        """Tap / website button after a break: begin the next focus round of the series."""
        if not self.focus_pending:
            return False
        self.cycle += 1
        self._next_round = True
        self.react('happy', now)
        self.transition(State.FOCUS, now)
        return True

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
        # At session boundaries, a single tap is the intentional acknowledgment. Keep it silent so
        # the transition cue is not mistaken for an ordinary playful tap.
        if self.focus_pending and self.start_next_round(now):
            return f'Tap: focus round {self.cycle} of {self.cycles} started. Lock in!'
        if self.state == State.SLEEPING:
            self.react('surprised', now)
            self.sounds.append('surprised')
            self.wake(now)
            return 'Tap woke the cat up.'
        if self.alert_active(now) and self.acknowledge(now):
            return 'Tap: break acknowledged, timer started. Relax!'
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
            # every few seconds at first, then calmer; it keeps waiting for the tap either way
            fast = now - self.entered < self.config.break_alert_seconds
            self.next_alert = now + (self.BREAK_CUE_FAST if fast else self.READY_CUE_SECONDS)
        if self.state == State.GREETING and now - self.entered >= self.config.greeting_seconds:
            self.transition(State.IDLE, now)
        elif self.state == State.FOCUS and self.timer.expired(now):
            self._reward_event('focus_complete')
            self.sessions += 1
            self.transition(State.CELEBRATION, now)
            self.celebrate_then_break = True
            self.next_break_reward_id = uuid.uuid4().hex
        elif self.state == State.CELEBRATION and now - self.entered >= self.config.celebration_seconds:
            self._break_after_focus = self.celebrate_then_break
            self.transition(State.BREAK if self.celebrate_then_break else State.IDLE, now)
        elif self.state == State.BREAK and self.timer.expired(now):
            self.break_pending = False
            if not self.focus_pending:
                self._reward_event("break_complete")
            if 0 < self.cycle < self.cycles:
                if self.config.auto_advance_breaks:
                    self.focus_pending = True
                    self.start_next_round(now)
                    return
                if not self.focus_pending:            # next round waits for a tap
                    self.focus_pending = True
                    self.focus_pending_since = now
                    self.alert_until = 0.0
                    self.next_ready_cue = now
                if now >= self.next_ready_cue:
                    self.sounds.append('focus_ready')
                    fast = (self.focus_pending_since is not None and
                            now - self.focus_pending_since < self.config.break_alert_seconds)
                    self.next_ready_cue = now + (self.BREAK_CUE_FAST if fast else self.READY_CUE_SECONDS)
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
