"""Spendable XP ledger and avatar ownership, stored in the existing SQLite DB."""
from contextlib import contextmanager
from datetime import datetime, timezone
from .avatars import AVATARS, DEFAULT_AVATAR, PRICE, avatar_for


class Rewards:
    def __init__(self, db):
        self.db = db
        db.executescript('''
            CREATE TABLE IF NOT EXISTS xp_account (
                id INTEGER PRIMARY KEY CHECK(id=1), balance INTEGER NOT NULL CHECK(balance>=0),
                equipped TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS owned_avatars (avatar_id TEXT PRIMARY KEY);
            CREATE TABLE IF NOT EXISTS xp_events (
                event_id TEXT PRIMARY KEY, delta INTEGER NOT NULL,
                reason TEXT NOT NULL, created_at TEXT NOT NULL);
        ''')
        if 'reward_id' not in {row[1] for row in db.execute('PRAGMA table_info(tasks)')}:
            db.execute('ALTER TABLE tasks ADD COLUMN reward_id TEXT')
        db.execute('UPDATE tasks SET reward_id=lower(hex(randomblob(16))) WHERE reward_id IS NULL')
        db.execute('CREATE UNIQUE INDEX IF NOT EXISTS tasks_reward_id ON tasks(reward_id)')
        first = db.execute('INSERT OR IGNORE INTO xp_account VALUES(1,0,?)', (DEFAULT_AVATAR,)).rowcount
        db.execute('INSERT OR IGNORE INTO owned_avatars VALUES(?)', (DEFAULT_AVATAR,))
        if first:
            # No retroactive XP, and already-completed legacy tasks cannot be re-toggled for XP.
            for (reward_id,) in db.execute('SELECT reward_id FROM tasks WHERE done=1').fetchall():
                self.award('task:'+reward_id, 0, 'Previously completed task (migration)')
        db.commit()

    @contextmanager
    def atomic(self):
        # Works both inside the dashboard transaction and as a standalone operation.
        self.db.execute('SAVEPOINT xp_change')
        try:
            yield
        except BaseException:
            self.db.execute('ROLLBACK TO xp_change')
            self.db.execute('RELEASE xp_change')
            raise
        else:
            self.db.execute('RELEASE xp_change')

    def award(self, event_id, amount, reason):
        """Apply an event once; return actual XP change (including zero-floor clipping)."""
        if type(amount) is not int:
            raise ValueError('XP must be a whole number.')
        with self.atomic():
            inserted = self.db.execute('INSERT OR IGNORE INTO xp_events VALUES(?,0,?,?)',
                                      (event_id, reason, datetime.now(timezone.utc).isoformat())).rowcount
            if not inserted:
                return 0
            balance = self.db.execute('SELECT balance FROM xp_account WHERE id=1').fetchone()[0]
            change = max(-balance, amount)
            self.db.execute('UPDATE xp_account SET balance=balance+? WHERE id=1', (change,))
            self.db.execute('UPDATE xp_events SET delta=? WHERE event_id=?', (change,event_id))
            return change

    def buy(self, avatar_id):
        avatar_for(avatar_id)
        with self.atomic():
            changed = self.db.execute('''UPDATE xp_account SET balance=balance-? WHERE id=1 AND balance>=?
                AND NOT EXISTS(SELECT 1 FROM owned_avatars WHERE avatar_id=?)''',
                                      (PRICE,PRICE,avatar_id)).rowcount
            if not changed:
                if self.db.execute('SELECT 1 FROM owned_avatars WHERE avatar_id=?',(avatar_id,)).fetchone():
                    raise ValueError('You already own this cat.')
                raise ValueError('You need 25 XP to buy this cat.')
            self.db.execute('INSERT INTO owned_avatars VALUES(?)',(avatar_id,))
            self.db.execute('INSERT INTO xp_events VALUES(?,?,?,?)',
                            ('purchase:'+avatar_id,-PRICE,'Avatar purchase',datetime.now(timezone.utc).isoformat()))

    def equip(self, avatar_id):
        avatar_for(avatar_id)
        with self.atomic():
            if not self.db.execute('SELECT 1 FROM owned_avatars WHERE avatar_id=?',(avatar_id,)).fetchone():
                raise ValueError('Purchase this cat before equipping it.')
            self.db.execute('UPDATE xp_account SET equipped=? WHERE id=1',(avatar_id,))

    def snapshot(self):
        balance, equipped = self.db.execute('SELECT balance,equipped FROM xp_account WHERE id=1').fetchone()
        owned = {row[0] for row in self.db.execute('SELECT avatar_id FROM owned_avatars')}
        return {'balance':balance,'equipped':equipped,'avatars':[
            {'id':a.id,'name':a.name,'owned':a.id in owned,'equipped':a.id == equipped,
             'price':0 if a.id == DEFAULT_AVATAR else PRICE,'preview':f'/avatars/{a.id}/idle.png',
             'frames':a.idle_frames} for a in AVATARS.values()]}
