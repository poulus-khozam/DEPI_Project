"""Read-only search of employees, used by the agent to find who a message is for.

Never returns national IDs. Joins the employee file with the verified accounts, so the
agent knows whether an employee has an account the bot can write to."""
from __future__ import annotations

import logging
import sqlite3
from contextlib import closing
from dataclasses import dataclass

from app.services.identity import normalize_empno, normalize_name, to_ascii

log = logging.getLogger("rag-bot")

MAX_MATCHES = 5
MAX_PER_GROUP = 5  # names listed for each of: registered, not registered


@dataclass(frozen=True)
class EmployeeMatch:
    empno: str
    name: str
    telegram_id: int | None  # None: the employee has not verified an account with the bot


@dataclass(frozen=True)
class SearchResult:
    registered: list[EmployeeMatch]  # up to MAX_PER_GROUP who verified an account with the bot
    unregistered: list[EmployeeMatch]  # up to MAX_PER_GROUP who did not
    registered_total: int
    unregistered_total: int
    used_query: str  # the words that matched (may be shorter than the query asked)

    @property
    def total(self) -> int:
        return self.registered_total + self.unregistered_total


class EmployeeLookup:
    def __init__(self, db_path: str) -> None:
        self._db = db_path

    def _rows(self) -> list[tuple[str, str, int | None]]:
        try:
            with closing(sqlite3.connect(self._db)) as conn:
                return conn.execute(
                    "SELECT e.empno, e.name, v.telegram_id "
                    "FROM employees e LEFT JOIN verified_users v ON v.empno = e.empno"
                ).fetchall()
        except sqlite3.Error:
            log.exception("employee lookup failed")
            return []

    def _match(self, rows, query: str) -> list[EmployeeMatch]:
        digits = to_ascii(query)
        if digits.isdigit():
            wanted = normalize_empno(digits)
            return [EmployeeMatch(e, n, tg) for e, n, tg in rows if e == wanted]
        words = normalize_name(query).split()
        if not words:
            return []
        return [
            EmployeeMatch(e, n, tg)
            for e, n, tg in rows
            if all(w in normalize_name(n) for w in words)
        ]

    def search(self, query: str) -> SearchResult:
        """Employees matching an employee number or all the words of a name, split into
        those who activated the bot and those who did not.

        When no employee has all the words (the query often carries the message text after
        the name), trailing words are dropped one by one until some employee matches."""
        query = (query or "").strip()
        rows = self._rows()
        words = query.split()
        found: list[EmployeeMatch] = []
        used = query
        if to_ascii(query).isdigit():
            found = self._match(rows, query)
        else:
            for n in range(len(words), 0, -1):
                used = " ".join(words[:n])
                found = self._match(rows, used)
                if found:
                    break
        registered = [m for m in found if m.telegram_id]
        unregistered = [m for m in found if not m.telegram_id]
        return SearchResult(
            registered[:MAX_PER_GROUP],
            unregistered[:MAX_PER_GROUP],
            len(registered),
            len(unregistered),
            used if found else "",
        )

    def find(self, query: str) -> tuple[list[EmployeeMatch], int]:
        """Exact search (all the words of the query): (up to MAX_MATCHES matches, total)."""
        found = self._match(self._rows(), (query or "").strip())
        return found[:MAX_MATCHES], len(found)

    def get(self, empno: str) -> EmployeeMatch | None:
        matches, _ = self.find(empno) if to_ascii(empno).isdigit() else ([], 0)
        return matches[0] if matches else None
