"""SQLite storage for contact lists used by the bot (reception staff now; landlines etc. later).

A row is one contact. `grp` is the duty group (1..4) for staff who rotate,
or NULL for a general contact that is always shown (e.g. the landline).
"""
from __future__ import annotations

import os
import sqlite3
from contextlib import closing

_SCHEMA = """
CREATE TABLE IF NOT EXISTS contacts (
    id       INTEGER PRIMARY KEY AUTOINCREMENT,
    category TEXT NOT NULL,      -- e.g. reception, landline
    grp      INTEGER,            -- duty group 1..4, or NULL for general contacts
    name     TEXT NOT NULL,
    phone    TEXT NOT NULL
);
"""


class SqliteContactsRepository:
    def __init__(self, path: str) -> None:
        self._path = path
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        with closing(self._connect()) as conn, conn:
            conn.executescript(_SCHEMA)

    def _connect(self) -> sqlite3.Connection:
        return sqlite3.connect(self._path)

    def replace_categories(
        self, categories: set[str], rows: list[tuple[str, int | None, str, str]]
    ) -> None:
        """Replaces every contact of the given categories; other categories stay untouched."""
        with closing(self._connect()) as conn, conn:
            conn.executemany(
                "DELETE FROM contacts WHERE category = ?", [(c,) for c in categories]
            )
            conn.executemany(
                "INSERT INTO contacts (category, grp, name, phone) VALUES (?, ?, ?, ?)", rows
            )

    def all(self) -> list[tuple[str, int | None, str, str]]:
        with closing(self._connect()) as conn:
            return conn.execute(
                "SELECT category, grp, name, phone FROM contacts ORDER BY id"
            ).fetchall()
