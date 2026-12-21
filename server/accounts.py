"""Local account labels and a dated ledger of reel counts for each USB device."""
from datetime import date
import sqlite3

PLATFORMS = ('Instagram', 'TikTok', 'YouTube', 'Facebook', 'Other')


class Accounts:
    def __init__(self, db):
        self.db = db
        db.executescript("""
            CREATE TABLE IF NOT EXISTS devices (
                uid TEXT PRIMARY KEY, name TEXT NOT NULL,
                paused INTEGER NOT NULL DEFAULT 0
            );
            CREATE TABLE IF NOT EXISTS accounts (
                id INTEGER PRIMARY KEY,
                uid TEXT NOT NULL,
                platform TEXT NOT NULL,
                handle TEXT NOT NULL,
                normalized TEXT NOT NULL,
                selected INTEGER NOT NULL DEFAULT 0,
                UNIQUE(uid, platform, normalized)
            );
            CREATE UNIQUE INDEX IF NOT EXISTS selected_account
                ON accounts(uid) WHERE selected = 1;
            CREATE TABLE IF NOT EXISTS reel_events (
                id INTEGER PRIMARY KEY,
                account_id INTEGER NOT NULL REFERENCES accounts(id),
                recorded_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                day TEXT NOT NULL,
                delta INTEGER NOT NULL,
                source TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS reel_days ON reel_events(account_id, day);
        """)

    def connect(self, uid, name):
        with self.db:
            self.db.execute("""INSERT INTO devices(uid,name) VALUES (?,?)
                ON CONFLICT(uid) DO UPDATE SET name=excluded.name""", (uid, name))
        return self.tracking(uid)

    def tracking(self, uid):
        row = self.db.execute("""SELECT a.id FROM accounts a JOIN devices d USING(uid)
            WHERE uid=? AND selected=1 AND paused=0""", (uid,)).fetchone()
        return row[0] if row else None

    def pause(self, uid, paused):
        with self.db:
            self.db.execute('UPDATE devices SET paused=? WHERE uid=?', (paused, uid))

    def offline(self, connected):
        rows = self.db.execute("""SELECT uid, name FROM devices
            UNION ALL SELECT DISTINCT uid, 'iPhone' FROM accounts
            WHERE uid NOT IN (SELECT uid FROM devices)""")
        return [dict(id=uid, name=name, accounts=self.list(uid))
                for uid, name in rows if uid not in connected and uid != 'sandbox']

    def list(self, uid):
        rows = self.db.execute("""
            SELECT a.id, a.platform, a.handle, a.selected,
                   COALESCE(SUM(e.delta), 0),
                   SUM(CASE WHEN e.day = ? THEN e.delta ELSE 0 END)
            FROM accounts a LEFT JOIN reel_events e ON e.account_id = a.id
            WHERE a.uid = ? GROUP BY a.id ORDER BY a.id
        """, (date.today().isoformat(), uid))
        return [dict(id=i, platform=platform, handle=handle, selected=bool(selected),
                     total=total, today=today)
                for i, platform, handle, selected, total, today in rows]

    def require(self, uid, account):
        if type(account) is not int or not self.db.execute(
                'SELECT 1 FROM accounts WHERE uid=? AND id=?', (uid, account)).fetchone():
            raise ValueError('Choose an account on this phone.')

    def add(self, uid, platform, handle):
        if platform not in PLATFORMS or not isinstance(handle, str):
            raise ValueError('Choose an app and enter an account handle.')
        handle = handle.strip().removeprefix('@')
        if not 1 <= len(handle) <= 64 or not all(c.isalnum() or c in '._-' for c in handle):
            raise ValueError('Use letters, numbers, dots, underscores or hyphens.')
        with self.db:
            try:
                row = self.db.execute(
                    'INSERT INTO accounts(uid,platform,handle,normalized) VALUES (?,?,?,?)',
                    (uid, platform, handle, handle.casefold()))
            except sqlite3.IntegrityError as exc:
                raise ValueError('This account is already saved on this phone.') from exc
            self._select(uid, row.lastrowid)

    def _select(self, uid, account):
        self.db.execute('UPDATE devices SET paused=0 WHERE uid=?', (uid,))
        self.db.execute('UPDATE accounts SET selected=0 WHERE uid=? AND selected=1', (uid,))
        self.db.execute('UPDATE accounts SET selected=1 WHERE uid=? AND id=?', (uid, account))

    def select(self, uid, account):
        self.require(uid, account)
        with self.db:
            self._select(uid, account)

    def record(self, uid, account, delta, source='manual'):
        self.require(uid, account)
        if type(delta) is not int or not 0 < abs(delta) <= 10000:
            raise ValueError('Enter a whole number from 1 to 10,000.')
        day = date.today().isoformat()
        with self.db:
            if delta < 0:
                today, = self.db.execute(
                    'SELECT COALESCE(SUM(delta),0) FROM reel_events WHERE account_id=? AND day=?',
                    (account, day)).fetchone()
                if today + delta < 0:
                    raise ValueError('You cannot subtract more than today’s count.')
            self.db.execute('INSERT INTO reel_events(account_id,day,delta,source) VALUES (?,?,?,?)',
                            (account, day, delta, source))

    def history(self, uid, account):
        self.require(uid, account)
        rows = self.db.execute("""
            SELECT day, SUM(delta) FROM reel_events WHERE account_id=?
            GROUP BY day ORDER BY day DESC LIMIT 30
        """, (account,))
        return [dict(day=day, count=count) for day, count in rows]
