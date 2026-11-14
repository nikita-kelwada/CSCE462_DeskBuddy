"""Companion state and animation events; no GPIO, audio, or display dependencies."""
from enum import Enum
import logging
from timer import Countdown

log = logging.getLogger(__name__)


class State(str, Enum):
    SLEEPING = 'sleeping'
    GREETING = 'greeting'
    IDLE = 'idle'
    FOCUS = 'focus'
    BREAK = 'break'
    CELEBRATION = 'celebration'


class Companion:
    def __init__(self, config, now):
        self.config = config
        self.state = State.SLEEPING
        self.entered = self.last_activity = now
        self.person_present = False
        self.timer = Countdown()
        self.sessions = 0
        self.react_until = 0.0
        self.sounds = []

    def transition(self, state, now):
        state = State(state)
        if self.state == state:
            return
        log.info('State %s -> %s', self.state.value, state.value)
        self.state, self.entered, self.last_activity = state, now, now
        self.timer.cancel()
        if state == State.FOCUS:
            self.timer.start(self.config.focus_seconds, now)
        elif state == State.BREAK:
            self.timer.start(self.config.break_seconds, now)
        sound = {State.GREETING: 'greeting', State.BREAK: 'notification', State.CELEBRATION: 'celebration'}.get(state)
        if sound:
            self.sounds.append(sound)

    def interact(self, action, now):
        self.last_activity = now
        if action == 'tap':
            self.react_until = now + 0.65
            self.sounds.append('tap')
            if self.state == State.SLEEPING:
                self.transition(State.GREETING, now)
            elif self.state == State.BREAK:
                self.transition(State.CELEBRATION, now)
        elif action == 'focus':
            self.transition(State.FOCUS, now)
        elif action in State._value2member_map_:
            self.transition(State(action), now)

    def update(self, detected, now):
        if detected:
            self.last_activity = now
        if detected and not self.person_present and self.state == State.SLEEPING:
            self.transition(State.GREETING, now)
        self.person_present = detected
        if self.state == State.GREETING and now - self.entered >= self.config.greeting_seconds:
            self.transition(State.IDLE, now)
        elif self.state == State.FOCUS and self.timer.expired(now):
            self.sessions += 1
            self.transition(State.BREAK, now)
        elif self.state == State.BREAK and self.timer.expired(now):
            self.transition(State.CELEBRATION, now)
        elif self.state == State.CELEBRATION and now - self.entered >= self.config.celebration_seconds:
            self.transition(State.IDLE, now)
        elif self.state == State.IDLE and now - self.last_activity >= self.config.sleep_seconds:
            self.transition(State.SLEEPING, now)

    def drain_sounds(self):
        result, self.sounds = self.sounds, []
        return result
