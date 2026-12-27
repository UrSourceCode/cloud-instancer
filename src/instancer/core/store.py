"""SQLite reservation, transition and audit logic shared by workers and callers."""

import fcntl
import json
import sqlite3
import threading
from contextlib import contextmanager
from pathlib import Path

from .states import CREATING, TRANSITIONS, Conflict, QuotaError, Slot, State


class Store:
    def __init__(self, directory: Path):
        self.directory = directory
        directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        self._owner = (directory / "service.lock").open("a")
        try:
            # Recovery is safe for our in-process executor only after exclusive startup.
            fcntl.flock(self._owner, fcntl.LOCK_EX | fcntl.LOCK_NB)
            self.db = sqlite3.connect(directory / "instances.sqlite", check_same_thread=False)
        except BaseException:
            self._owner.close()
            raise
        self._lock = threading.RLock()
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS instances (
                generation TEXT PRIMARY KEY,
                event TEXT NOT NULL, platform TEXT NOT NULL,
                challenge TEXT NOT NULL, team TEXT NOT NULL,
                snapshot TEXT NOT NULL, state TEXT NOT NULL,
                requested_at INTEGER NOT NULL, updated_at INTEGER NOT NULL,
                startup_deadline INTEGER NOT NULL, ready_at INTEGER,
                expires_at INTEGER, hard_deadline INTEGER, released_at INTEGER,
                endpoints TEXT, last_error TEXT,
                version INTEGER NOT NULL DEFAULT 0,
                attempt INTEGER NOT NULL DEFAULT 0, due INTEGER NOT NULL DEFAULT 0,
                claim TEXT, action TEXT, recovering INTEGER NOT NULL DEFAULT 0,
                applied_intent INTEGER NOT NULL DEFAULT 0,
                stopping INTEGER NOT NULL DEFAULT 0, held INTEGER NOT NULL DEFAULT 0
            );
            CREATE UNIQUE INDEX IF NOT EXISTS uq_active_team
                ON instances(event, platform, challenge, team) WHERE released_at IS NULL;
            CREATE INDEX IF NOT EXISTS queue ON instances(due, requested_at)
                WHERE released_at IS NULL AND held=0 AND claim IS NULL;
            CREATE TABLE IF NOT EXISTS audit (
                id INTEGER PRIMARY KEY, generation TEXT NOT NULL, at INTEGER NOT NULL,
                previous TEXT, state TEXT NOT NULL, detail TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS history ON audit(generation);
        """)

    def close(self):
        self.db.close()
        self._owner.close()

    @contextmanager
    def transaction(self):
        with self._lock, self.db:
            self.db.execute("BEGIN IMMEDIATE")
            yield

    def current(self, slot: Slot):
        return self.db.execute("""
            SELECT * FROM instances WHERE event=? AND platform=? AND challenge=?
            AND team=? AND released_at IS NULL
        """, slot.key).fetchone()

    def get(self, generation):
        return self.db.execute("SELECT * FROM instances WHERE generation=?",
                               (generation,)).fetchone()

    def insert(self, slot, generation, snapshot, quota, now):
        count = self.db.execute(
            "SELECT count(*) FROM instances WHERE event=? AND released_at IS NULL",
            (slot.event,),
        ).fetchone()[0]
        if count >= quota:
            raise QuotaError("event capacity reached")
        deadline = now + snapshot["lifetime"]["startup_seconds"] * 1000
        self.db.execute("""
            INSERT INTO instances(generation,event,platform,challenge,team,snapshot,
                                  state,requested_at,updated_at,startup_deadline)
            VALUES(?,?,?,?,?,?,?,?,?,?)
        """, (generation, *slot.key, json.dumps(snapshot), State.REQUESTED, now, now, deadline))
        self._audit(generation, now, None, State.REQUESTED, "reserved")
        return self.get(generation)

    def _audit(self, generation, now, previous, state, detail):
        self.db.execute("""
            INSERT INTO audit(generation,at,previous,state,detail) VALUES(?,?,?,?,?)
        """, (generation, now, previous, state, detail))

    def change(self, row, now, detail, *, state=None, **fields):
        """Call inside transaction(). Column names are internal constants only."""
        previous = State(row["state"])
        state = state or previous
        if state != previous:
            if state not in TRANSITIONS[previous]:
                raise Conflict(f"illegal transition {previous} -> {state}")
            fields.setdefault("attempt", 0)
            fields.setdefault("due", 0)
        fields.update(state=state, updated_at=now)
        assignments = ", ".join(f"{column}=?" for column in fields)
        result = self.db.execute(f"""
            UPDATE instances SET {assignments}, version=version+1
            WHERE generation=? AND state=? AND version=? AND claim IS ?
        """, (*fields.values(), row["generation"], previous, row["version"], row["claim"]))
        if result.rowcount != 1:
            raise Conflict("stale worker or state")
        self._audit(row["generation"], now, previous, state, detail)
        return self.get(row["generation"])

    def stop(self, row, now, reason):
        if row["stopping"] or row["state"] in (State.FAILED, State.DESTROYED):
            return row
        # Let an in-flight phase drain. Its worker must observe stopping at commit.
        state = None if row["claim"] or row["recovering"] else State.STOPPING
        return self.change(row, now, reason, stopping=1, state=state, endpoints=None)

    def expire(self, row, now):
        if row is None or row["stopping"]:
            return row
        if row["state"] == State.READY and now >= row["expires_at"]:
            return self.stop(row, now, "lease expired")
        if row["state"] in CREATING and now >= row["startup_deadline"]:
            return self.stop(row, now, "startup timeout")
        return row

    def reconcile(self, now):
        rows = self.db.execute("""
            SELECT * FROM instances WHERE released_at IS NULL AND stopping=0
            AND ((state='READY' AND expires_at<=?) OR
                 (state NOT IN ('READY','FAILED') AND startup_deadline<=?))
        """, (now, now)).fetchall()
        for row in rows:
            self.expire(row, now)

    def next_job(self, now):
        return self.db.execute("""
            SELECT * FROM instances WHERE released_at IS NULL AND held=0
                AND claim IS NULL AND due<=? AND state!='READY'
            ORDER BY stopping DESC, due, requested_at, rowid LIMIT 1
        """, (now,)).fetchone()
