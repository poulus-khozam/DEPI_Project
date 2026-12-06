"""Links a Telegram account to an employee number. Stores no national IDs."""
from __future__ import annotations

import os
import sqlite3
from contextlib import closing
from datetime import datetime

_SCHEMA = """
CREATE TABLE IF NOT EXISTS verified_users (
    telegram_id INTEGER PRIMARY KEY,
    empno       TEXT NOT NULL,
    verified_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_verified_empno ON verified_users (empno);
CREATE TABLE IF NOT EXISTS verify_failures (
    chat_id INTEGER NOT NULL,
    day     TEXT NOT NULL,
    fails   INTEGER NOT NULL,
    PRIMARY KEY (chat_id, day)
);
CREATE TABLE IF NOT EXISTS empno_failures (
    empno        TEXT PRIMARY KEY,
    fails        INTEGER NOT NULL,
    last_fail    TEXT NOT NULL,
    locked_until TEXT
);
"""


class SqliteIdentityRepository:
    def __init__(self, path: str) -> None:
        self._path = path
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        with closing(self._connect()) as conn:
            conn.executescript(_SCHEMA)

    def _connect(self) -> sqlite3.Connection:
        return sqlite3.connect(self._path)

    def empno_of(self, telegram_id: int) -> str | None:
        with closing(self._connect()) as conn:
            row = conn.execute(
                "SELECT empno FROM verified_users WHERE telegram_id = ?", (telegram_id,)
            ).fetchone()
        return row[0] if row else None

    def owner_of(self, empno: str) -> int | None:
        with closing(self._connect()) as conn:
            row = conn.execute(
                "SELECT telegram_id FROM verified_users WHERE empno = ?", (empno,)
            ).fetchone()
        return row[0] if row else None

    def save(self, telegram_id: int, empno: str) -> None:
        with closing(self._connect()) as conn, conn:
            conn.execute(
                "INSERT OR REPLACE INTO verified_users (telegram_id, empno, verified_at) "
                "VALUES (?, ?, ?)",
                (telegram_id, empno, datetime.now().isoformat(timespec="seconds")),
            )

    def count_verified(self) -> int:
        """Employees (not accounts) that have registered so far."""
        with closing(self._connect()) as conn:
            return conn.execute("SELECT COUNT(DISTINCT empno) FROM verified_users").fetchone()[0]

    def locked_until(self, empno: str) -> str | None:
        with closing(self._connect()) as conn:
            row = conn.execute(
                "SELECT locked_until FROM empno_failures WHERE empno = ?", (empno,)
            ).fetchone()
        return row[0] if row else None

    def add_empno_failure(
        self, empno: str, now: str, max_fails: int, lock_until: str, forget_before: str
    ) -> bool:
        """Counts a wrong attempt on this employee number, from any account.

        Failures older than `forget_before` are forgotten. Returns True when this attempt
        reaches `max_fails`: the number is then locked until `lock_until` and the count restarts."""
        with closing(self._connect()) as conn, conn:
            row = conn.execute(
                "SELECT fails, last_fail FROM empno_failures WHERE empno = ?", (empno,)
            ).fetchone()
            fails = 1 if row is None or row[1] < forget_before else row[0] + 1
            if fails >= max_fails:
                conn.execute(
                    "INSERT OR REPLACE INTO empno_failures (empno, fails, last_fail, locked_until) "
                    "VALUES (?, 0, ?, ?)",
                    (empno, now, lock_until),
                )
                return True
            conn.execute(
                "INSERT OR REPLACE INTO empno_failures (empno, fails, last_fail, locked_until) "
                "VALUES (?, ?, ?, (SELECT locked_until FROM empno_failures WHERE empno = ?))",
                (empno, fails, now, empno),
            )
            return False

    def clear_empno_failures(self, empno: str) -> None:
        with closing(self._connect()) as conn, conn:
            conn.execute("DELETE FROM empno_failures WHERE empno = ?", (empno,))

    def failures_on(self, chat_id: int, day: str) -> int:
        with closing(self._connect()) as conn:
            row = conn.execute(
                "SELECT fails FROM verify_failures WHERE chat_id = ? AND day = ?",
                (chat_id, day),
            ).fetchone()
        return row[0] if row else 0

    def add_failure(self, chat_id: int, day: str) -> int:
        """Counts one wrong attempt for this chat on this day and returns the new total."""
        with closing(self._connect()) as conn, conn:
            conn.execute(
                "INSERT INTO verify_failures (chat_id, day, fails) VALUES (?, ?, 1) "
                "ON CONFLICT (chat_id, day) DO UPDATE SET fails = fails + 1",
                (chat_id, day),
            )
            row = conn.execute(
                "SELECT fails FROM verify_failures WHERE chat_id = ? AND day = ?",
                (chat_id, day),
            ).fetchone()
        return row[0]
