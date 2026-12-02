"""Local productivity dashboard and robot API. No third-party web dependencies."""
import argparse
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import logging
import math
import ipaddress
from http.cookies import SimpleCookie, CookieError
from pathlib import Path
import secrets
import signal
import socket
import sqlite3
import subprocess
import threading
import time
from urllib.parse import urlsplit

from .behaviors import State
from .avatars import AVATARS, avatar_for
from .rewards import Rewards
from .config import load_config
from .main import Application
from .motors import WHEEL_SPEED_LEVELS

from .paths import ROOT


class Dashboard:
    def __init__(self, config, database, hardware=False, sound=False, display=False, live_camera=False):
        self.lock = threading.RLock()
        self.stop = threading.Event()
        self.error = None
        self.token = secrets.token_urlsafe(32)
        self.drive_epoch = secrets.token_urlsafe(16)
        self.drive_owner = None
        self.last_checkpoint = 0.0
        self.last_inhibited = True
        self.db = sqlite3.connect(str(database), check_same_thread=False)
        # WAL + synchronous=NORMAL: commits no longer fsync the SD card, which stalled the
        # control loop > 0.25 s at state changes and tripped the motor watchdog.
        self.db.execute('PRAGMA journal_mode=WAL')
        self.db.execute('PRAGMA synchronous=NORMAL')
        self.db.executescript('''
            CREATE TABLE IF NOT EXISTS tasks (
                id INTEGER PRIMARY KEY, title TEXT NOT NULL, project TEXT NOT NULL,
                done INTEGER NOT NULL DEFAULT 0);
            CREATE TABLE IF NOT EXISTS sessions (
                id INTEGER PRIMARY KEY, finished_at TEXT NOT NULL,
                seconds REAL NOT NULL, task_title TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value REAL NOT NULL);
            CREATE TABLE IF NOT EXISTS runtime (id INTEGER PRIMARY KEY CHECK(id=1), payload TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS phone_sessions (token TEXT PRIMARY KEY, until REAL NOT NULL);
        ''')
        self.rewards = Rewards(self.db)
        wheel_speed_limit = WHEEL_SPEED_LEVELS[0]
        for key, value in self.db.execute('SELECT key, value FROM settings'):
            if key in ('focus_seconds', 'break_seconds', 'audio_volume', 'lofi_volume'):
                setattr(config, key, value)
            elif key == 'focus_repeats' and value == int(value) and 1 <= value <= 100:
                config.focus_repeats = int(value)        # stored as REAL: 3 comes back as 3.0
            elif key == 'focus_goal_seconds':
                config.focus_goal_seconds = value
            elif key in ('display_mirror','display_rotate_180') and value in (0,1):
                setattr(config,key.removeprefix('display_'),bool(value))
            elif key == 'wheel_speed_limit' and math.isfinite(value):
                wheel_speed_limit = next((level for level in WHEEL_SPEED_LEVELS
                                          if math.isclose(value, level, abs_tol=1e-6)), wheel_speed_limit)
        try:
            config.validate(hardware)
            self.app = Application(config, hardware=hardware, headless=not display, mute=not sound,
                                   sound_in_headless=sound, live_camera=live_camera)
        except BaseException:
            self.db.close()
            raise
        self.app.motors.set_speed_limit(wheel_speed_limit)
        self.app.follow = config.follow_enabled
        self.display_requested = display
        self.display_error = None
        self.active_task = None
        self.session_task = ''
        self.session_seconds = config.focus_seconds
        self.drive_sequences = {}
        for key, value in self.db.execute('SELECT key, value FROM settings'):
            if key == 'attention_enabled':
                self.app.attention.enabled = bool(value)
            elif key == 'phone_coach_enabled':
                self.app.phone_coach.enabled = bool(value)
            elif key == 'phone_coach_approach':
                self.app.phone_coach.allow_approach = bool(value)
            elif key == 'water_enabled':
                self.app.water_enabled = bool(value)
            elif key == 'follow_enabled':
                self.app.follow = bool(value)
            elif key == 'lofi_enabled' and self.app.lofi is not None:
                self.app.lofi.enabled = bool(value)
            elif key == 'lofi_mode' and self.app.lofi is not None and value in (0, 1, 2):
                self.app.lofi.mode = ('auto', 'paused', 'stopped')[int(value)]
        self.thread = threading.Thread(target=self._run, name='dashboard-control', daemon=True)
        self.app.companion.avatar_id = self.rewards.snapshot()["equipped"]
        self._restore_session()

    def _restore_session(self):
        row = self.db.execute('SELECT payload FROM runtime WHERE id=1').fetchone()
        if row is None:
            return
        try:
            saved = json.loads(row[0])
            phase = saved['state']
            remaining, total, planned = saved['remaining'], saved['total'], saved['planned']
            if phase not in ('focus', 'break') or any(
                    isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v)
                    for v in (remaining, total, planned)) or not 0 <= remaining <= total <= 7200 or not 0 < planned <= 7200:
                raise ValueError('Invalid saved session')
            now = time.monotonic()
            self.app.companion.transition(State(phase), now)
            self.app.companion.timer.start(remaining, now)
            self.app.companion.timer.total_seconds = total
            self.app.companion.timer.pause(now)
            cycle, cycles = saved.get('cycle'), saved.get('cycles')
            if type(cycle) is int and type(cycles) is int and 1 <= cycle <= cycles <= 100:
                self.app.companion.cycle, self.app.companion.cycles = cycle, cycles   # resume the series
                focus_length = saved.get('focus_length', planned)
                break_length = saved.get('break_length', total if phase == 'break' else self.app.config.break_seconds)
                if any(isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) or not 1 <= v <= 7200
                       for v in (focus_length, break_length)):
                    raise ValueError('Invalid saved cycle lengths')
                self.app.companion.cycle_focus_seconds = focus_length
                self.app.companion.cycle_break_seconds = break_length
            reward_id = saved.get('reward_id')
            if isinstance(reward_id,str) and len(reward_id) == 32 and all(ch in '0123456789abcdef' for ch in reward_id):
                self.app.companion.reward_phase_id = reward_id
            self.app.companion.sounds.clear()  # restored timers wait quietly for explicit resume
            self.session_seconds = planned
            self.session_task = str(saved.get('title', 'Open focus'))[:200]
            task_id = saved.get('active_task')
            if isinstance(task_id, int) and self.db.execute('SELECT id FROM tasks WHERE id=?', (task_id,)).fetchone():
                self.active_task = task_id
            self.app.notify('focus', 'Previous timer recovered paused. Resume when you’re ready; no downtime was counted.')
        except (ValueError, KeyError, TypeError):
            logging.warning('Discarding an invalid saved timer')
            self.app.companion.reward_phase_id = None
            self.app.companion.reward_events.clear()
            self.app.companion.transition(State.IDLE, time.monotonic())
            self.db.execute('DELETE FROM runtime')
            self.db.commit()

    def _checkpoint(self, now):
        c = self.app.companion
        # A break with no countdown yet is recovered at full length, paused.
        between_rounds = ((c.state == State.CELEBRATION and c.celebrate_then_break)
                          or (c.break_pending and c.timer.deadline is None and c.timer.paused_remaining is None))
        if c.state in (State.FOCUS, State.BREAK) or between_rounds:
            # A completed focus is already recorded. Recover its upcoming break paused
            # rather than losing the series or recording the focus a second time.
            payload = {'state': 'break' if between_rounds else c.state.value,
                       'remaining': c.cycle_break_seconds if between_rounds else c.timer.remaining(now),
                       'total': c.cycle_break_seconds if between_rounds else c.timer.total_seconds, 'planned': self.session_seconds,
                       'title': self.session_task, 'active_task': self.active_task,
                       'cycle': c.cycle, 'cycles': c.cycles,
                       'focus_length': c.cycle_focus_seconds, 'break_length': c.cycle_break_seconds,
                       'reward_id': c.next_break_reward_id if c.state == State.CELEBRATION else c.reward_phase_id}
            self.db.execute('INSERT OR REPLACE INTO runtime VALUES(1,?)', (json.dumps(payload),))
        else:
            self.db.execute('DELETE FROM runtime')
        self.last_checkpoint = now

    def _settle_rewards(self):
        c = self.app.companion
        if c.reward_events and not self.db.in_transaction:
            self.db.execute('BEGIN')  # ledger + timer checkpoint commit together
        while c.reward_events:
            event = c.reward_events[0]
            kind = event['kind']
            amount = math.floor(event['seconds']/60) if kind == 'focus_complete' else 5 if kind == 'break_complete' else -5
            change = self.rewards.award('phase:'+event['id'],amount,kind)
            c.reward_events.popleft()
            if change:
                self.app.notify('reward', f'{change:+d} XP · {kind.replace("_", " ")}')
                character = getattr(self.app.display,'character',None)
                if change > 0 and hasattr(character,'earned_xp'):
                    character.earned_xp(change)

    def revoke_drive(self):
        """Invalidate the phone's manual-drive lease. Only stops the wheels if someone is actually
        driving by hand: app.drive('stop') also cancels autonomous moves and turns Follow off, which
        used to kill the back-away at every focus start and silently disable Follow."""
        self.drive_epoch = secrets.token_urlsafe(16)
        driving = time.monotonic() < self.app.manual_until   # a live hand-drive lease (an old owner may be stale)
        self.drive_owner = None
        if driving:
            self.app.drive('stop', time.monotonic())

    def start(self):
        self.app.start()
        self.thread.start()

    def display_step(self):
        """SDL window/event handling stays on the main thread (including macOS)."""
        with self.lock:
            if self.display_requested and self.app.display is None:
                if time.monotonic() < getattr(self, 'display_retry_at', 0):
                    return
                try:
                    from .display import Display
                    self.app.display = Display(self.app.config)
                    self.display_error = None
                except Exception:
                    logging.exception('LED display could not open')
                    try:
                        import pygame
                        pygame.display.quit()
                        pygame.font.quit()
                    except ImportError:
                        pass
                    # Autonomous robot: keep retrying (e.g. the desktop isn't ready yet at boot).
                    self.display_retry_at = time.monotonic() + 5
                    if self.display_error is None:
                        self.display_error = 'The LED window could not open; retrying. Check the screen and desktop session.'
                        self.app.notify('display',self.display_error)
            elif not self.display_requested and self.app.display is not None:
                self.app.display.close()
                self.app.display = None
        if not self.app.display:
            return
        for action in self.app.display.events():
            try:
                if action in ('quit', 'q'):
                    with self.lock:
                        self.revoke_drive()
                        self.display_requested = False
                        self.app.display.close()
                        self.app.display = None
                    return
                elif action in ('space', 'x', 't', 'a'):
                    self.command('/api/robot', {'action': {'space':'stop', 'x':'reset', 't':'tap', 'a':'follow'}[action]})
                elif action == 'f':
                    c = self.app.companion
                    command = ('resume' if c.timer.paused_remaining is not None else 'pause') if c.state in (State.FOCUS, State.BREAK) else 'start'
                    self.command('/api/timer', {'action': command})
                elif action in ('m', 'r'):
                    with self.lock:
                        self.app.handle(action, time.monotonic())
                        self.app.config.mirror = self.app.display.mirror
                        self.app.config.rotate_180 = self.app.display.rotate
            except ValueError as exc:
                with self.lock:
                    self.app.notify('companion', str(exc))
        with self.lock:
            now = time.monotonic()
            try:
                self.app.display.render(self.app.companion, now, self.app.safety.reason, hint=self.app.current_hint(now))
            except Exception:
                # Never let the screen take the robot down: close it and reopen shortly.
                logging.exception('LED display failed; reopening')
                try:
                    self.app.display.close()
                except Exception:
                    pass
                self.app.display = None
                self.display_retry_at = now + 3

    def _run(self):
        try:
            while not self.stop.is_set():
                with self.lock:
                    now = time.monotonic()
                    before = self.app.companion.sessions
                    phase = self.app.companion.state
                    self.app.tick(now, render_display=False)
                    if not self.last_inhibited and self.app.motors.inhibited:
                        self.revoke_drive()
                    self.last_inhibited = self.app.motors.inhibited
                    if phase != State.FOCUS and self.app.companion.state == State.FOCUS:
                        self.revoke_drive()
                        self.session_seconds = self.app.companion.timer.total_seconds
                        row = self.db.execute('SELECT title FROM tasks WHERE id=?', (self.active_task,)).fetchone()
                        self.session_task = row[0] if row else 'Open focus'
                    if self.app.companion.sessions > before:
                        self.db.execute('INSERT INTO sessions(finished_at, seconds, task_title) VALUES(?,?,?)',
                                        (datetime.now(timezone.utc).isoformat(), self.session_seconds, self.session_task))
                    self._settle_rewards()
                    if now - self.last_checkpoint >= 1 or phase != self.app.companion.state:
                        self._checkpoint(now)
                    self.db.commit()
                self.stop.wait(1 / self.app.config.control_hz)
        except BaseException:
            logging.exception('Dashboard controller failed')
            self.error = 'Controller stopped. Restart the app after inspecting the logs.'
            self.app.safety.trip(self.error)
            self.stop.set()

    def snapshot(self):
        with self.lock:
            a = self.app
            now = time.monotonic()
            person, ranges = a.camera.snapshot(), a.ranges.snapshot()
            break_waiting = (a.companion.break_pending and a.companion.timer.deadline is None
                             and a.companion.timer.paused_remaining is None)
            tasks = [dict(zip(('id', 'title', 'project', 'done'), row))
                     for row in self.db.execute('SELECT id,title,project,done FROM tasks ORDER BY done,id DESC')]
            sessions = [dict(zip(('id', 'finished_at', 'seconds', 'task_title'), row))
                        for row in self.db.execute('SELECT id,finished_at,seconds,task_title FROM sessions ORDER BY id DESC LIMIT 100')]
            today = datetime.now().astimezone().date()
            # Aggregate all records, even when the history list is bounded.
            all_sessions = self.db.execute('SELECT finished_at,seconds FROM sessions').fetchall()
            today_seconds = sum(s for stamp, s in all_sessions
                                if datetime.fromisoformat(stamp).astimezone().date() == today)
            today_count = sum(datetime.fromisoformat(stamp).astimezone().date() == today for stamp, _ in all_sessions)
            return {'token': self.token, 'mode': 'hardware' if a.hardware else 'simulation',
                    'camera_mode': 'live' if a.live_camera else 'simulation',
                    'audio': {'available': a.audio.available, 'volume': a.audio.volume},
                    'display': {'enabled': a.display is not None, 'requested':self.display_requested,
                                'error':self.display_error, 'mirror':a.config.mirror,
                                'rotate_180':a.config.rotate_180,
                                'animation':getattr(getattr(getattr(a.display, 'character', None), 'behavior', None), 'animation_name', None)},
                    'rewards': self.rewards.snapshot(),
                    'drive_epoch': self.drive_epoch,
                    'error': self.error, 'state': a.companion.state.value,
                    # a break waiting for its tap shows its full length (timer not running yet)
                    'remaining': a.companion.break_length() if break_waiting else a.companion.timer.remaining(now),
                    'timer_seconds': a.companion.break_length() if break_waiting else a.companion.timer.total_seconds,
                    'break_pending': a.companion.break_pending,
                    'break_running': a.companion.state == State.BREAK and (a.companion.timer.deadline is not None or a.companion.timer.paused_remaining is not None),
                    'paused': a.companion.timer.paused_remaining is not None,
                    'focus_seconds': a.config.focus_seconds, 'break_seconds': a.config.break_seconds,
                    'focus_repeats': a.config.focus_repeats, 'cycle': a.companion.cycle, 'cycles': a.companion.cycles,
                    'focus_goal_seconds': a.config.focus_goal_seconds,
                    'cycle_focus_seconds': a.companion.cycle_focus_seconds,
                    'cycle_break_seconds': a.companion.cycle_break_seconds,
                    'active_task': self.active_task, 'tasks': tasks, 'sessions': sessions,
                    'phone_coach': a.phone_coach.snapshot(now),
                    'attention': dict(a.attention.snapshot(now), suppressed_by_phone=a.phone_coach.enabled), 'events': list(a.events),
                    'alert': a.companion.alert_active(now),
                    'focus_pending': a.companion.focus_pending,
                    'follower': a.follower.snapshot(),
                    'autonomy': a.facing.snapshot(now),
                    'water_enabled': a.water_enabled,
                    'today': {'sessions': today_count, 'seconds': today_seconds,
                              'completed_tasks': sum(bool(t['done']) for t in tasks)},
                    'robot': {'follow': a.follow, 'inhibited': a.motors.inhibited,
                              # wheels turned in the last 1.5 s: motor pulses are shorter than the
                              # page's poll interval, so a raw motor reading would mostly miss them
                              'moving': now - a.last_moving < 1.5,
                              'reason': a.safety.reason, 'left': a.motors.output.left,
                              'right': a.motors.output.right, 'distance': ranges.distance_m if isinstance(ranges.distance_m, (int, float)) and math.isfinite(ranges.distance_m) else None,
                              'range_valid': ranges.valid, 'person': person.detected,
                              'face_visible': person.face_visible,
                              'phone_detection': a.camera.phone_diagnostics() if hasattr(a.camera, 'phone_diagnostics') else None,
                              'camera_events': a.camera.detection_events() if hasattr(a.camera, 'detection_events') else [],
                              'drive_limit': a.config.forward_speed,
                              'wheel_speed_limit': a.motors.speed_limit,
                              'lofi': a.lofi.status() if a.lofi is not None else {'enabled': False, 'available': False},
                              'wheel_speed_level': next(i + 1 for i, value in enumerate(WHEEL_SPEED_LEVELS)
                                                        if value == a.motors.speed_limit),
                              'manual_active': now < a.manual_until,
                              'reverse_allowed': not a.hardware or a.config.rear_verified,
                              'camera_valid': person.valid and now - person.timestamp <= a.config.camera_timeout,
                              'x': person.x if math.isfinite(person.x) else 0, 'edges': a.safety.previous_edges or {},
                              'ir': a.safety.previous_ir if a.safety.previous_ir is not None else {}}}

    def command(self, path, data):
        with self.lock:
            a, now = self.app, time.monotonic()
            if self.error and path != '/api/robot':
                raise ValueError(self.error)
            if path == '/api/drive':
                client, sequence = data.get('client'), data.get('sequence')
                if (not isinstance(client, str) or not 1 <= len(client) <= 80 or
                        type(sequence) is not int or sequence < 0):
                    raise ValueError('Drive commands require a client identifier and sequence number.')
                if sequence <= self.drive_sequences.get(client, -1):
                    return self.snapshot()  # delayed packets cannot restart a released command
                if client not in self.drive_sequences and len(self.drive_sequences) >= 128:
                    raise ValueError('Too many drive clients. Restart the server.')
                direction = data.get('direction')
                if direction != 'stop' and data.get('epoch') != self.drive_epoch:
                    raise ValueError('Drive authorization changed. Release the control and try again.')
                if (direction != 'stop' and self.drive_owner not in (None, client)
                        and now < a.manual_until):
                    raise ValueError('Another controller is driving. Wait for it to release.')
                self.drive_sequences[client] = sequence
                # Manual controls have one fixed speed, bounded by every direction's limit.
                # Old clients cannot override it by sending a speed field.
                a.drive(direction, now, min(a.config.forward_speed, a.config.reverse_speed, a.config.turn_speed))
                self.drive_owner = None if direction == 'stop' else client
            elif path == '/api/lofi':
                if a.lofi is None:
                    raise ValueError('Lo-fi needs the robot app started with sound.')
                action = data.get('action')
                if action == 'enabled':
                    enabled = data.get('enabled')
                    if type(enabled) is not bool:
                        raise ValueError('enabled must be true or false')
                    a.lofi.enabled = enabled
                    if enabled:
                        a.lofi.mode = 'auto'
                        self.db.execute('INSERT OR REPLACE INTO settings VALUES(?,?)', ('lofi_mode', 0))
                    self.db.execute('INSERT OR REPLACE INTO settings VALUES(?,?)', ('lofi_enabled', int(enabled)))
                elif action in ('play', 'pause', 'stop'):
                    a.lofi.mode = {'play': 'playing', 'pause': 'paused', 'stop': 'stopped'}[action]
                    if action == 'play':
                        a.lofi.enabled = True
                        self.db.execute('INSERT OR REPLACE INTO settings VALUES(?,?)', ('lofi_enabled', 1))
                    elif action == 'stop':
                        a.lofi.stop()
                    self.db.execute('INSERT OR REPLACE INTO settings VALUES(?,?)',
                                    ('lofi_mode', {'auto': 0, 'paused': 1, 'stopped': 2, 'playing': 0}[a.lofi.mode]))
                elif action == 'skip':
                    if a.lofi.mode in ('paused', 'stopped'):
                        a.lofi.mode = 'playing'
                        a.lofi.enabled = True
                    a.lofi.skip()
                    self.db.execute('INSERT OR REPLACE INTO settings VALUES(?,?)', ('lofi_enabled', int(a.lofi.enabled)))
                    self.db.execute('INSERT OR REPLACE INTO settings VALUES(?,?)', ('lofi_mode', 0))
                elif action == 'volume':
                    volume = data.get('volume')
                    if isinstance(volume, bool) or not isinstance(volume, (int, float)) or not math.isfinite(volume) or not 0 <= volume <= 1:
                        raise ValueError('Music volume must be from 0 to 100%.')
                    a.config.lofi_volume = float(volume)
                    self.db.execute('INSERT OR REPLACE INTO settings VALUES(?,?)', ('lofi_volume', float(volume)))
                else:
                    raise ValueError('Unknown lo-fi action.')
                self.db.commit()
                a.notify('settings', 'Lo-fi settings updated.')
            elif path == '/api/movement':
                level = data.get('wheel_speed_level')
                if type(level) is not int or not 1 <= level <= len(WHEEL_SPEED_LEVELS):
                    raise ValueError('Choose a wheel speed level from 1 to 5.')
                value = WHEEL_SPEED_LEVELS[level - 1]
                a.motors.set_speed_limit(value)
                self.db.execute('INSERT OR REPLACE INTO settings VALUES(?,?)',
                                ('wheel_speed_limit', float(value)))
                self.db.commit()
                a.notify('settings', f'Wheel speed set to level {level} ({round(value * 100)}%).')
            elif path == '/api/display':
                action = data.get('action')
                if action in ('open','close'):
                    self.revoke_drive()
                    self.display_requested = action == 'open'
                    self.display_error = None
                elif action == 'settings':
                    values = {name:data[name] for name in ('mirror','rotate_180') if name in data}
                    if not values or any(type(value) is not bool for value in values.values()):
                        raise ValueError('Display settings must be booleans.')
                    for name,value in values.items():
                        setattr(a.config,name,value)
                        self.db.execute('INSERT OR REPLACE INTO settings VALUES(?,?)',(f'display_{name}',int(value)))
                        if a.display is not None:
                            setattr(a.display,'rotate' if name == 'rotate_180' else name,value)
                else:
                    raise ValueError('Unknown display action.')
            elif path == '/api/audio':
                action = data.get('action')
                if action == 'volume':
                    a.audio.set_volume(data.get('volume'))
                    a.config.audio_volume = a.audio.volume
                    self.db.execute('INSERT OR REPLACE INTO settings VALUES(?,?)',
                                    ('audio_volume', a.audio.volume))
                elif action == 'test':
                    if not a.audio.available:
                        raise ValueError('Robot audio unavailable. Start with --sound and check the Pi audio output.')
                    a.audio.play('tap')
                else:
                    raise ValueError('Unknown audio action.')
            elif path == '/api/autonomy':
                action = data.get('action')
                self.revoke_drive()
                if action == 'toggle':
                    a.facing.enabled = not a.facing.enabled
                    a.facing.cancel('Waiting for arrival, check-in or break' if a.facing.enabled else 'Autonomous facing is off')
                elif action == 'face':
                    if a.motors.inhibited:
                        raise ValueError('Inspect the surface and reset the safety latch first.')
                    if a.follower.active and a.follower.mission != 'face':
                        raise ValueError('The robot is busy with a study-session move. Try again in a moment.')
                    if not a.face_person('operator', now, explicit=True):
                        raise ValueError('Wait for the facing cooldown before trying again.')
                elif action == 'park':
                    a.facing.enabled = False
                    a.facing.cancel('Parked by operator')
                    a.phone_coach.snooze_until = now + 300
                    a.phone_coach.clear_evidence()
                else:
                    raise ValueError('Unknown autonomy action.')
                a.notify('companion', a.facing.reason)
            elif path == '/api/phone-coach':
                action = data.get('action')
                if action not in ('toggle', 'approach', 'snooze'):
                    raise ValueError('Unknown phone coaching action.')
                self.revoke_drive()
                coach = a.phone_coach
                coach.reset_episode()
                coach.ack_until = 0.0
                coach.cancel_motion()        # any setting change parks a check-in move (revoke_drive no longer does)
                if action == 'toggle':
                    coach.enabled = not coach.enabled
                    coach.snooze_until = 0
                elif action == 'approach':
                    coach.allow_approach = not coach.allow_approach
                else:
                    coach.snooze_until = now + 300
                self.db.executemany('INSERT OR REPLACE INTO settings VALUES(?,?)',
                                    [('phone_coach_enabled', int(coach.enabled)),
                                     ('phone_coach_approach', int(coach.allow_approach))])
                self.db.commit()
                a.notify('companion', 'Phone-use reminder settings updated.')
            elif path == '/api/coach':
                action = data.get('action')
                if action == 'toggle':
                    a.attention.enabled = not a.attention.enabled
                    if not a.attention.enabled:
                        a.facing.cancel('Attention check-ins disabled')
                    self.db.execute('INSERT OR REPLACE INTO settings VALUES(?,?)',
                                    ('attention_enabled', int(a.attention.enabled)))
                    self.db.commit()
                elif action == 'snooze':
                    a.attention.snooze_until = now + 300
                    a.facing.cancel('Check-ins snoozed')
                    a.notify('attention', 'Check-ins snoozed for five minutes.')
                elif action == 'water':
                    a.water_enabled = not a.water_enabled
                    a.water_elapsed = 0.0
                    self.db.execute('INSERT OR REPLACE INTO settings VALUES(?,?)', ('water_enabled', int(a.water_enabled)))
                    self.db.commit()
                else:
                    raise ValueError('Unknown coaching action.')
            elif path == '/api/avatars':
                action = data.get('action')
                avatar_id = data.get('avatar')
                if action == 'buy':
                    self.rewards.buy(avatar_id)
                elif action == 'equip':
                    self.rewards.equip(avatar_id)
                    a.companion.avatar_id = avatar_id
                else:
                    raise ValueError('Unknown avatar action.')
            elif path == '/api/tasks':
                action = data.get('action', 'add')
                if action == 'add':
                    title = str(data.get('title', '')).strip()
                    project = str(data.get('project', 'Personal')).strip() or 'Personal'
                    if not title or len(title) > 200 or len(project) > 60:
                        raise ValueError('Use a task title of 1–200 characters and a project of up to 60.')
                    self.db.execute('INSERT INTO tasks(title,project,reward_id) VALUES(?,?,lower(hex(randomblob(16))))', (title, project))
                else:
                    task_id = data.get('id')
                    row = self.db.execute('SELECT title,done FROM tasks WHERE id=?', (task_id,)).fetchone()
                    if row is None:
                        raise ValueError('Task does not exist.')
                    if action == 'toggle':
                        self.db.execute('UPDATE tasks SET done=1-done WHERE id=?', (task_id,))
                        if not row[1]:
                            # Opaque identity survives toggles and cannot collide when a deleted numeric ID is reused.
                            self.db.execute('UPDATE tasks SET reward_id=lower(hex(randomblob(16))) WHERE id=? AND reward_id IS NULL',(task_id,))
                            reward_id = self.db.execute('SELECT reward_id FROM tasks WHERE id=?',(task_id,)).fetchone()[0]
                            change = self.rewards.award('task:'+reward_id,10,'Task completed')
                            character = getattr(a.display, 'character', None)
                            if change and hasattr(character, 'completion'):
                                character.completion('task',xp=change)
                    elif action == 'delete':
                        self.db.execute('DELETE FROM tasks WHERE id=?', (task_id,))
                        if self.active_task == task_id:
                            self.active_task = None
                    elif action == 'select':
                        self.active_task = task_id
                    elif action == 'edit':
                        title = data.get('title')
                        project = data.get('project','Personal')
                        if (not isinstance(title,str) or not 1 <= len(title.strip()) <= 200
                                or not isinstance(project,str) or len(project.strip()) > 60):
                            raise ValueError('Use a title of 1–200 characters and a project up to 60.')
                        self.db.execute('UPDATE tasks SET title=?,project=? WHERE id=?',
                                        (title.strip(),project.strip() or 'Personal',task_id))
                    else:
                        raise ValueError('Unknown task action.')
                self.db.commit()
            elif path == '/api/settings':
                values = {}
                for key in ('focus_seconds', 'break_seconds'):
                    value = data.get(key)
                    if isinstance(value, bool) or not isinstance(value, (int, float)) or not 1 <= value <= 7200:
                        raise ValueError('Durations must be between 1 and 7200 seconds.')
                    values[key] = value
                if 'focus_repeats' in data:            # optional for clients changing only the lengths
                    repeats = data['focus_repeats']
                    if type(repeats) is not int or not 1 <= repeats <= 100:
                        raise ValueError('Choose a whole number from 1 to 100 cycles.')
                    values['focus_repeats'] = repeats
                goal = data.get('focus_goal_seconds', a.config.focus_goal_seconds)
                if (isinstance(goal, bool) or not isinstance(goal, (int, float)) or not math.isfinite(goal)
                        or not 0 <= goal <= 86400):
                    raise ValueError('Study time goal must be between 0 and 24 hours.')
                if goal:
                    cycles = math.ceil(goal / (values['focus_seconds'] + values['break_seconds']))
                    if cycles > 100:
                        raise ValueError('This time goal needs over 100 cycles. Increase the focus or break length.')
                    values['focus_repeats'] = cycles
                values['focus_goal_seconds'] = goal
                for key, value in values.items():
                    setattr(a.config, key, value)
                    self.db.execute('INSERT OR REPLACE INTO settings VALUES(?,?)', (key, value))
                self.db.commit()
            elif path == '/api/timer':
                action = data.get('action')
                if action == 'start':
                    if a.companion.state in (State.FOCUS, State.BREAK, State.CELEBRATION):
                        raise ValueError('Reset the current timer before starting a new focus session.')
                    row = self.db.execute('SELECT title FROM tasks WHERE id=?', (self.active_task,)).fetchone()
                    self.session_task = row[0] if row else 'Open focus'
                    self.session_seconds = a.config.focus_seconds
                    self.revoke_drive()
                    a.companion.transition(State.FOCUS, now)
                    a.notify('focus', 'Focus session started.')
                elif action == 'pause':
                    if a.companion.state not in (State.FOCUS, State.BREAK):
                        raise ValueError('Start a timer first.')
                    a.companion.timer.pause(now)
                    self.revoke_drive()
                elif action == 'resume':
                    a.companion.timer.resume(now)
                elif action == 'reset':
                    self.revoke_drive()
                    a.companion.transition(State.IDLE, now)
                elif action == 'break':
                    if a.companion.state == State.FOCUS:
                        raise ValueError('Reset the focus session before starting a break.')
                    a.companion.transition(State.BREAK, now)
                    self.revoke_drive()
                    a.face_person('break', now)
                    a.notify('companion', 'Break session started.')
                else:
                    raise ValueError('Unknown timer action.')
            elif path == '/api/robot':
                action = data.get('action')
                allowed = {'stop': 'space', 'reset': 'x', 'follow': 'a', 'tap': 't',
                           'sleep': '1', 'wake': '2'}
                simulated = {'up': 'up', 'down': 'down', 'left': 'left', 'right': 'right',
                             'edge': 'e', 'camera_fault': 'v', 'sensor_fault': 'i', 'person': 'p',
                             'target_left': 'j', 'target_center': 'k', 'target_right': 'l',
                             'near': '7', 'ideal': '8', 'far': '9'}
                if action == 'acknowledge':
                    if not a.acknowledge(now):
                        raise ValueError('Nothing to acknowledge right now.')
                    return self.snapshot()
                if action in ('physical_tap2', 'physical_tap3'):
                    if a.hardware:
                        raise ValueError('Simulated tap input is unavailable in hardware mode.')
                    a.sensors.set(taps=int(action[-1]))
                    return self.snapshot()
                if action == 'physical_tap':
                    if a.hardware:
                        raise ValueError('Simulated tap input is unavailable in hardware mode.')
                    a.sensors.set(tap=True)
                    return self.snapshot()
                if action == 'phone':
                    if a.live_camera:
                        raise ValueError('Mock phone injection is unavailable with a live camera.')
                    a.camera.set(phone_visible=not a.camera.snapshot().phone_visible)
                    return self.snapshot()
                if action in ('face', 'obstacle'):
                    if a.hardware:
                        raise ValueError('Sensor injection is simulation only.')
                    if action == 'face':
                        if a.live_camera:
                            raise ValueError('Mock face injection is unavailable with a live camera.')
                        a.camera.set(face_visible=not a.camera.snapshot().face_visible)
                    else:
                        a.sensors.set(obstacle=not a.sensors.read_ir()['front_left'])
                    return self.snapshot()
                if action in simulated and a.hardware:
                    raise ValueError('Manual wheel pulses and sensor injection are simulation only.')
                if a.live_camera and action in ('person', 'camera_fault', 'target_left', 'target_center', 'target_right'):
                    raise ValueError('Mock camera controls are unavailable with a live camera.')
                key = allowed.get(action) or simulated.get(action)
                if key is None:
                    raise ValueError('Unknown robot action.')
                if action in ('stop', 'reset') and a.companion.wake(now):
                    a.notify('companion', 'Robot button pressed: the cat woke up.')
                if action == 'reset':
                    self.revoke_drive()
                    if not a.safety.reset():
                        raise ValueError('Reset blocked: inspect sensors and wait for healthy readings to settle.')
                elif action in ('sleep', 'wake'):
                    if a.companion.state in (State.FOCUS, State.BREAK):
                        raise ValueError('End the current timer before changing companion modes.')
                    self.revoke_drive()
                    a.handle(key, now)
                    a.notify('companion', 'Rest mode enabled.' if action == 'sleep' else 'Companion awake.')
                else:
                    previous_follow = a.follow
                    if action in ('stop', 'follow'):
                        self.revoke_drive()
                    if action == 'follow':
                        a.follow = not previous_follow
                        a.follow_choice = a.follow          # the user's choice: auto-enable respects it
                        a.follow_blocked = False
                        self.db.execute('INSERT OR REPLACE INTO settings VALUES(?,?)', ('follow_enabled', int(a.follow)))
                    else:
                        a.handle(key, now)
                    if action == 'tap':
                        a.notify('reaction', 'Tap acknowledged.')
            else:
                raise ValueError('Unknown API endpoint.')
            if path != '/api/drive':
                self._settle_rewards()
                self._checkpoint(now)
                self.db.commit()
            return self.snapshot()

    def load_phone_sessions(self):
        """Paired phones survive restarts/reboots (wall-clock expiry)."""
        with self.lock:
            self.db.execute('DELETE FROM phone_sessions WHERE until <= ?', (time.time(),))
            self.db.commit()
            return dict(self.db.execute('SELECT token, until FROM phone_sessions'))

    def save_phone_session(self, token, until):
        with self.lock:
            self.db.execute('INSERT OR REPLACE INTO phone_sessions VALUES(?,?)', (token, until))
            self.db.commit()

    def close(self):
        self.stop.set()
        if self.thread.is_alive():
            self.thread.join(timeout=3)
        try:
            with self.lock:
                self._settle_rewards()
                self._checkpoint(time.monotonic())
                self.db.commit()
        finally:
            self.app.close()
            self.db.close()


class Server(ThreadingHTTPServer):
    daemon_threads = True

    SESSION_SECONDS = 30 * 24 * 60 * 60  # a paired phone stays paired for 30 days

    def __init__(self, address, handler):
        super().__init__(address, handler)
        # 0.0.0.0 = every network the Pi joins (home Wi-Fi, phone hotspot...): the Host header
        # must then be one of the Pi's own private addresses or its .local name.
        self.any_interface = address[0] == '0.0.0.0'
        self.allowed_hosts = {f'localhost:{self.server_port}', f'127.0.0.1:{self.server_port}'}
        if not self.any_interface:
            self.allowed_hosts.add(f'{address[0]}:{self.server_port}')
        self.lan_enabled = self.any_interface or not ipaddress.ip_address(address[0]).is_loopback
        self.lan_cache = (0.0, set())
        self.pair_code = f'{secrets.randbelow(1000000):06d}'
        self.pair_lock = threading.Lock()
        self.pair_attempts = {}
        self.phone_sessions = {}

    def addresses(self):
        """The Pi's current private IPv4 addresses (they change between networks)."""
        try:
            out = subprocess.run(['hostname', '-I'], capture_output=True, text=True, timeout=2).stdout.split()
        except (OSError, subprocess.SubprocessError):
            out = []
        result = []
        for item in out:
            try:
                ip = ipaddress.IPv4Address(item)
            except ValueError:
                continue
            if ip.is_private and not ip.is_loopback:
                result.append(str(ip))
        return result

    def lan_hosts(self):
        stamp, hosts = self.lan_cache
        if time.monotonic() - stamp > 5:
            name = socket.gethostname()
            hosts = {f'{ip}:{self.server_port}' for ip in self.addresses()}
            hosts |= {f'{name}.local:{self.server_port}', f'{name}:{self.server_port}'}
            self.lan_cache = (time.monotonic(), hosts)
        return hosts

    def connect_text(self):
        ips = self.addresses() if self.any_interface else [next(iter(h for h in self.allowed_hosts
                                                                     if not h.startswith(('localhost', '127.'))), '').split(':')[0]]
        where = ips[0] if ips and ips[0] else f'{socket.gethostname()}.local'
        return f'Phone: {where}:{self.server_port}   code {self.pair_code}'

    def pair(self, address, code):
        with self.pair_lock:
            now = time.monotonic()
            self.pair_attempts = {ip: times for ip, times in self.pair_attempts.items()
                                  if times and now - times[-1] < 60}
            attempts = [t for t in self.pair_attempts.get(address, []) if now - t < 60]
            if len(attempts) >= 5 or len(self.pair_attempts) >= 128:
                return 429, None
            attempts.append(now)
            self.pair_attempts[address] = attempts
            if not isinstance(code, str) or not secrets.compare_digest(code.encode(), self.pair_code.encode()):
                return 403, None
            wall = time.time()
            self.phone_sessions = {key: until for key, until in self.phone_sessions.items() if until > wall}
            if len(self.phone_sessions) >= 16:
                return 429, None
            session = secrets.token_urlsafe(32)
            self.phone_sessions[session] = wall + self.SESSION_SECONDS
            dashboard = getattr(self, 'dashboard', None)
            if dashboard is not None and hasattr(dashboard, 'save_phone_session'):
                dashboard.save_phone_session(session, self.phone_sessions[session])
            return 200, session


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        logging.debug(fmt, *args)

    def send(self, status, body, content_type='application/json', *, cookie=None):
        if not isinstance(body, bytes):
            body = json.dumps(body, allow_nan=False).encode()
        self.send_response(status)
        self.send_header('Content-Type', content_type)
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Cache-Control', 'no-store')
        if cookie:
            self.send_header('Set-Cookie', cookie)
        self.send_header('Referrer-Policy', 'no-referrer')
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('Content-Security-Policy', "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; frame-ancestors 'none'")
        self.end_headers()
        self.wfile.write(body)

    def trusted_host(self):
        host = self.headers.get('Host')
        return host in self.server.allowed_hosts or (self.server.any_interface and host in self.server.lan_hosts())

    def authorized(self):
        local_hosts = (f'localhost:{self.server.server_port}', f'127.0.0.1:{self.server.server_port}')
        if ipaddress.ip_address(self.client_address[0]).is_loopback and self.headers.get('Host') in local_hosts:
            return True
        try:
            cookies = SimpleCookie(self.headers.get('Cookie', ''))
            session = cookies['companion_phone'].value
        except (KeyError, ValueError, CookieError):
            return False
        with self.server.pair_lock:
            return self.server.phone_sessions.get(session, 0) > time.time()

    def do_GET(self):
        if not self.trusted_host():
            return self.send(403, {'error': 'Use the robot address printed by the server.'})
        path = urlsplit(self.path).path
        if path.startswith('/api/') and not self.authorized():
            return self.send(401, {'error': 'Pair this phone using the code shown on the robot screen.'})
        if path == '/api/state':
            return self.send(200, self.server.dashboard.snapshot())
        if path == '/api/camera.jpg':
            camera = self.server.dashboard.app.camera
            frame = camera.preview() if hasattr(camera, 'preview') else None
            if frame is None:
                return self.send(503, {'error': 'Waiting for a live camera frame.'})
            return self.send(200, frame, 'image/jpeg')
        files = {'/': ('index.html', 'text/html; charset=utf-8'),
                 '/app.js': ('app.js', 'text/javascript; charset=utf-8'),
                 '/style.css': ('style.css', 'text/css; charset=utf-8'),
                 '/camera': ('camera.html', 'text/html; charset=utf-8'),
                 '/camera.js': ('camera.js', 'text/javascript; charset=utf-8')}
        files['/fonts/PixelifySans.ttf'] = ('fonts/PixelifySans.ttf','font/ttf')
        if path.startswith('/avatars/'):
            parts = path.split('/')
            if len(parts) == 4 and parts[2] in AVATARS and parts[3] == 'idle.png':
                return self.send(200, avatar_for(parts[2]).path('idle').read_bytes(), 'image/png')
            return self.send(404, {'error':'Unknown avatar preview.'})
        if path == '/cat-logo.png':
            return self.send(200,(ROOT/'assets/cats'/'MochiFree'/'Idle.png').read_bytes(),'image/png')
        if path == '/ui-atlas.png':
            return self.send(200,(ROOT/'assets/cats'/'CatUIFree'/'free.png').read_bytes(),'image/png')
        files['/robot'] = ('index.html', 'text/html; charset=utf-8')
        if path in files:
            filename, mime = files[path]
            return self.send(200, (ROOT / 'web' / filename).read_bytes(), mime)
        return self.send(404, {'error': 'Not found'})

    def do_POST(self):
        if not self.trusted_host():
            return self.send(403, {'error': 'Invalid host.'})
        origin = self.headers.get('Origin')
        if origin and origin != f"http://{self.headers.get('Host')}":
            return self.send(403, {'error': 'Invalid origin.'})
        path = urlsplit(self.path).path
        pairing = path == '/api/pair'
        if not pairing:
            if not self.authorized():
                return self.send(401, {'error': 'Pair this phone before using robot controls.'})
            if not secrets.compare_digest(self.headers.get('X-Control-Token', ''), self.server.dashboard.token):
                return self.send(403, {'error': 'Reload the dashboard before sending commands.'})
        try:
            size = int(self.headers.get('Content-Length', 0))
            if not 0 < size <= 8192:
                raise ValueError('Invalid request size.')
            if self.headers.get_content_type() != 'application/json':
                raise ValueError('JSON body required.')
            data = json.loads(self.rfile.read(size))
            if not isinstance(data, dict):
                raise ValueError('JSON object required.')
            if pairing:
                if not self.server.lan_enabled:
                    return self.send(400, {'error': 'Phone access is not enabled on this server.'})
                status, session = self.server.pair(self.client_address[0], data.get('code'))
                if status != 200:
                    return self.send(status, {'error': 'Too many attempts. Wait a minute.' if status == 429 else 'That code does not match. Tap the robot 4 times to show the code on its screen.'})
                return self.send(200, {'paired': True}, cookie=f'companion_phone={session}; HttpOnly; SameSite=Strict; Path=/; Max-Age={Server.SESSION_SECONDS}')
            result = self.server.dashboard.command(path, data)
            self.send(200, result)
        except (ValueError, TypeError, sqlite3.InterfaceError, sqlite3.ProgrammingError) as exc:
            self.send(400, {'error': str(exc)})
        except Exception:
            logging.exception('API command failed')
            self.server.dashboard.app.safety.trip('API failure; inspect logs')
            self.send(500, {'error': 'Command failed. Robot stopped; inspect server logs.'})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--port', type=int, default=8000)
    parser.add_argument('--host', default='127.0.0.1', help="'lan' = phones on whatever network the Pi joins; or a specific private Wi-Fi IPv4 address")
    parser.add_argument('--config')
    parser.add_argument('--hardware', action='store_true')
    parser.add_argument('--sound', action='store_true', help='Play robot notification tones via Pygame')
    parser.add_argument('--display', action='store_true', help='Run the HDMI/Pygame companion with this same controller')
    parser.add_argument('--fullscreen', action='store_true')
    parser.add_argument('--windowed', action='store_true', help='LED screen in a window instead of fullscreen')
    parser.add_argument('--live-camera', action='store_true', help='Use real vision with simulated motors/sensors')
    parser.add_argument('--autonomy', action='store_true', help='Enable bounded facing; no autonomous translation')
    parser.add_argument('--demo', action='store_true', help='Simulation with 20-second focus and 5-second breaks; temporary data')
    parser.add_argument('--duration', type=float, help='Optional bounded run in seconds')
    parser.add_argument('--database')
    args = parser.parse_args()
    any_interface = args.host == 'lan'
    try:
        address = ipaddress.IPv4Address('0.0.0.0' if any_interface else args.host)
        if not any_interface and (address.is_unspecified or address.is_multicast or address.is_reserved or not address.is_private):
            raise ValueError()
    except ValueError:
        parser.error("--host must be 'lan', localhost (127.0.0.1) or a specific private Wi-Fi IPv4 address")
    if args.demo and (args.hardware or args.live_camera):
        parser.error('--demo requires entirely simulated hardware and camera')
    if args.duration is not None and (not math.isfinite(args.duration) or args.duration <= 0):
        parser.error('--duration must be positive and finite')
    database = args.database or (':memory:' if args.demo else str(ROOT / 'data' / 'productivity.sqlite3'))
    logging.basicConfig(level=logging.INFO, format='%(asctime)s %(levelname)s %(message)s')
    if args.hardware:
        # every follower decision (one line per camera frame) -> data/follow.log, for tuning on the robot
        (ROOT / 'data').mkdir(exist_ok=True)
        follow_log = logging.FileHandler(ROOT / 'data' / 'follow.log')
        follow_log.setFormatter(logging.Formatter('%(asctime)s.%(msecs)03d %(message)s', '%H:%M:%S'))
        logging.getLogger('follow').addHandler(follow_log)        # missions start/stop
        logging.getLogger('follow.trace').addHandler(follow_log)  # every decision (file only)
        # presence / companion state changes -> data/companion.log (idle, waiting, sleep tuning)
        companion_log = logging.FileHandler(ROOT / 'data' / 'companion.log')
        companion_log.setFormatter(logging.Formatter('%(asctime)s.%(msecs)03d %(message)s', '%H:%M:%S'))
        logging.getLogger('companion.presence').addHandler(companion_log)
    Path(database).parent.mkdir(parents=True, exist_ok=True)
    dashboard = None
    server = None
    server_thread = None
    deadline_timer = None
    try:
        config = load_config(args.config)
        config.fullscreen = (config.fullscreen or args.fullscreen) and not args.windowed
        config.autonomy_enabled = config.autonomy_enabled or args.autonomy or args.demo
        if args.demo:
            config.focus_seconds, config.break_seconds = 20, 5
            config.attention_grace_seconds, config.attention_nudge_seconds = 3, 8
            config.phone_grace_seconds = 3
            config.auto_turn_cooldown = 3
        dashboard = Dashboard(config, database, args.hardware, args.sound, args.display, args.live_camera)
        server = Server((str(address), args.port), Handler)
        server.dashboard = dashboard
        server.phone_sessions.update(dashboard.load_phone_sessions())
        if server.lan_enabled:
            # No terminal on an autonomous robot: show address + code on its screen.
            dashboard.app.connect_info = server.connect_text
            dashboard.app.hint_until = time.monotonic() + 180
        def shutdown(*_):
            dashboard.app.shutdown_event.set()
            dashboard.app.safety.trip('Server shutting down')
        signal.signal(signal.SIGINT, shutdown)
        signal.signal(signal.SIGTERM, shutdown)
        dashboard.start()
        if args.duration is not None:
            deadline_timer = threading.Timer(args.duration, shutdown)
            deadline_timer.daemon = True
            deadline_timer.start()
        hosts = (server.addresses() + [f'{socket.gethostname()}.local']) if any_interface else \
            ['localhost' if address.is_loopback else args.host]
        for host in hosts:
            print(f'Desk Companion: http://{host}:{server.server_port} ({"hardware" if args.hardware else "simulation"})', flush=True)
        if server.lan_enabled:
            print(f'Phone pairing code: {server.pair_code} (also shown on the robot screen; phones stay paired 30 days)', flush=True)
        server_thread = threading.Thread(target=server.serve_forever, kwargs={'poll_interval':0.2}, daemon=True)
        server_thread.start()
        while not dashboard.app.shutdown_event.is_set() and not dashboard.stop.is_set():
            dashboard.display_step()
            dashboard.app.shutdown_event.wait(1 / config.fps if dashboard.app.display else .1)
        return 1 if dashboard.error else 0
    finally:
        if deadline_timer:
            deadline_timer.cancel()
        if server_thread and server_thread.is_alive():
            server.shutdown()
            server_thread.join(timeout=3)
        if server:
            server.server_close()
        if dashboard:
            dashboard.close()


if __name__ == '__main__':
    raise SystemExit(main())
