"""Verifies that a Telegram user is a known employee before the bot serves them.

Employees (empno, name, nid) live in SQLite; emp.csv is only a one-time import source.
National ID (14 digits): first digit 2 -> 1900s, 3 -> 2000s, then YYMMDD of birth.

Bootstrap: while no employee file exists, only the bootstrap account can register.
Upload: only the uploader employee (or an administrator) can replace the file."""
from __future__ import annotations

import asyncio
import csv
import io
import logging
import os
import re
import sqlite3
from contextlib import closing
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from app.parsing.encoding import decode_bytes

log = logging.getLogger("rag-bot")

RETIREMENT_AGE = 60
MAX_DAILY_FAILURES = 3
MAX_EMPNO_FAILURES = 3  # wrong attempts on one employee number, from any account
EMPNO_FAILURE_WINDOW = timedelta(hours=24)  # older wrong attempts are forgotten
LOCKED_TEXT = "تجاوزت الحد المسموح (3 محاولات خاطئة اليوم) لهذه المحادثة. حاول مرة أخرى غداً."
NO_FILE_TEXT = "النظام بانتظار تحميل ملف الموظفين، لا يمكن التحقق من الهوية حالياً."
_ARABIC_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩", "0123456789")
_DIACRITICS = re.compile(r"[\u064B-\u065F\u0670\u0640]")  # harakat and tatweel


def to_ascii(text: str) -> str:
    return text.translate(_ARABIC_DIGITS).strip()


def normalize_name(name: str) -> str:
    s = _DIACRITICS.sub("", to_ascii(name))
    s = re.sub("[إأآ]", "ا", s).replace("ى", "ي").replace("ة", "ه")
    return re.sub(r"\s+", " ", s).strip().lower()


def first_name(name: str) -> str:
    """Only the first word of a name is compared during verification."""
    parts = normalize_name(name).split()
    return parts[0] if parts else ""


def normalize_empno(empno: str) -> str:
    s = to_ascii(empno)
    return s.lstrip("0") or "0"


def clean_nid(nid: str) -> str:
    return re.sub(r"[\s-]", "", to_ascii(nid))


def parse_empno(empno: str) -> str | None:
    """The employee number as typed (4 or 5 digits), or None if it is not valid."""
    digits = to_ascii(empno)
    return digits if re.fullmatch(r"\d{4,5}", digits) else None


def parse_nid(nid: str) -> date | None:
    """Birth date from a 14-digit national ID, or None if it is not valid."""
    digits = clean_nid(nid)
    if not re.fullmatch(r"\d{14}", digits) or digits[0] not in "23":
        return None
    century = 1900 if digits[0] == "2" else 2000
    try:
        return date(century + int(digits[1:3]), int(digits[3:5]), int(digits[5:7]))
    except ValueError:
        return None


def is_retired(birth: date, today: date) -> bool:
    try:
        retire_on = birth.replace(year=birth.year + RETIREMENT_AGE)
    except ValueError:  # 29 February
        retire_on = date(birth.year + RETIREMENT_AGE, 3, 1)
    return today >= retire_on


@dataclass(frozen=True)
class Employee:
    empno: str
    name: str
    nid: str


@dataclass(frozen=True)
class VerifyResult:
    ok: bool
    message: str


@dataclass(frozen=True)
class UploadResult:
    valid: int
    skipped: int


_EMP_SCHEMA = """
CREATE TABLE IF NOT EXISTS employees (
    empno TEXT PRIMARY KEY,
    name  TEXT NOT NULL,
    nid   TEXT NOT NULL
);
"""


class EmployeeDirectory:
    """Employees (empno, name, nid) stored in SQLite.

    If the table is empty at start-up and a legacy emp.csv exists, it is imported once.
    After that the CSV is no longer read and can be deleted."""

    def __init__(self, db_path: str, legacy_csv_path: str = "") -> None:
        self._db = db_path
        os.makedirs(os.path.dirname(db_path) or ".", exist_ok=True)
        with closing(self._connect()) as conn, conn:
            conn.executescript(_EMP_SCHEMA)
        self._import_legacy_csv(legacy_csv_path)

    def _connect(self) -> sqlite3.Connection:
        return sqlite3.connect(self._db)

    def _count(self) -> int:
        with closing(self._connect()) as conn:
            return conn.execute("SELECT COUNT(*) FROM employees").fetchone()[0]

    def _import_legacy_csv(self, path: str) -> None:
        if not path or not os.path.exists(path) or self._count() > 0:
            return
        with open(path, "rb") as f:
            text = decode_bytes(f.read()).lstrip("\ufeff")
        rows: dict[str, tuple[str, str, str]] = {}
        for raw in csv.DictReader(io.StringIO(text)):
            row = {(k or "").strip().lower(): (v or "").strip() for k, v in raw.items()}
            if not row.get("empno") or not row.get("nid"):
                continue
            key = normalize_empno(row["empno"])
            rows[key] = (key, row.get("name", ""), clean_nid(row["nid"]))
        self._write_all(list(rows.values()))
        log.info("employee directory imported from %s: %d rows (the CSV can be deleted)", path, len(rows))

    def _write_all(self, rows: list[tuple[str, str, str]]) -> None:
        """Replaces every employee in one transaction: either all rows are saved or none."""
        with closing(self._connect()) as conn, conn:
            conn.execute("DELETE FROM employees")
            conn.executemany("INSERT INTO employees (empno, name, nid) VALUES (?, ?, ?)", rows)

    def _get(self, key: str) -> Employee | None:
        with closing(self._connect()) as conn:
            row = conn.execute(
                "SELECT empno, name, nid FROM employees WHERE empno = ?", (key,)
            ).fetchone()
        return Employee(*row) if row else None

    async def get(self, empno: str) -> Employee | None:
        return await asyncio.to_thread(self._get, normalize_empno(empno))

    async def count(self) -> int:
        return await asyncio.to_thread(self._count)

    async def replace(self, data: bytes) -> UploadResult:
        """Validates an uploaded CSV and replaces all employees with its rows."""
        text = decode_bytes(data).lstrip("\ufeff")
        reader = csv.DictReader(io.StringIO(text))
        fields = {(f or "").strip().lower() for f in (reader.fieldnames or [])}
        if not {"empno", "name", "nid"} <= fields:
            raise ValueError("الملف يجب أن يحتوي الأعمدة: empno,name,nid")

        rows: list[tuple[str, str, str]] = []
        seen: set[str] = set()
        skipped = 0
        for raw in reader:
            row = {(k or "").strip().lower(): (v or "").strip() for k, v in raw.items()}
            empno_raw, name, nid = row.get("empno", ""), row.get("name", ""), clean_nid(row.get("nid", ""))
            if not empno_raw or not name or parse_nid(nid) is None:
                skipped += 1
                continue
            key = normalize_empno(empno_raw)
            if key in seen:
                skipped += 1
                continue
            seen.add(key)
            rows.append((key, name, nid))
        if not rows:
            raise ValueError("لا توجد صفوف صالحة في الملف.")

        await asyncio.to_thread(self._write_all, rows)
        return UploadResult(valid=len(rows), skipped=skipped)


class IdentityService:
    def __init__(
        self,
        directory: EmployeeDirectory,
        repo,
        tz: ZoneInfo,
        bootstrap: tuple[str, str, str] | None = None,
        uploader_empno: str = "",
        lock_minutes: int = 60,
        notify=None,
    ) -> None:
        self._dir = directory
        self._repo = repo
        self._tz = tz
        self._bootstrap = bootstrap  # (empno, name, nid) allowed before any file exists
        self._uploader = normalize_empno(uploader_empno) if uploader_empno else ""
        self._lock = timedelta(minutes=max(1, lock_minutes))
        self._notify = notify  # async (text) -> None, sends to the administrators

    def set_notifier(self, notify) -> None:
        self._notify = notify

    async def _alert(self, text: str) -> None:
        """Best effort: a failed alert must never break verification."""
        if not self._notify:
            return
        try:
            await self._notify(text)
        except Exception:
            log.exception("admin alert failed")

    def _now(self) -> datetime:
        return datetime.now(self._tz)

    async def _lock_remaining(self, empno: str) -> int:
        """Minutes left on this employee number's lock (0 when it is not locked)."""
        until = await asyncio.to_thread(self._repo.locked_until, empno)
        if not until:
            return 0
        seconds = (datetime.fromisoformat(until) - self._now()).total_seconds()
        return int(-(-seconds // 60)) if seconds > 0 else 0  # rounded up to whole minutes

    async def _fail_empno(self, chat_id: int, empno: str, reason: str) -> VerifyResult:
        """A wrong attempt on an employee number: counts for the chat and for the number."""
        now = self._now()
        locked = await asyncio.to_thread(
            self._repo.add_empno_failure,
            empno,
            now.isoformat(),
            MAX_EMPNO_FAILURES,
            (now + self._lock).isoformat(),
            (now - EMPNO_FAILURE_WINDOW).isoformat(),
        )
        if locked:
            minutes = int(self._lock.total_seconds() // 60)
            await self._alert(
                f"🔒 تم قفل الرقم الوظيفي {empno} مؤقتاً لمدة {minutes} دقيقة "
                f"بعد {MAX_EMPNO_FAILURES} محاولات تحقق خاطئة.\n"
                f"آخر محاولة من المحادثة: {chat_id}"
            )
        return await self._fail(chat_id, reason)

    def _today(self) -> date:
        return datetime.now(self._tz).date()

    async def failures_left(self, chat_id: int) -> int:
        """Wrong attempts still allowed today for this chat."""
        used = await asyncio.to_thread(self._repo.failures_on, chat_id, self._today().isoformat())
        return max(0, MAX_DAILY_FAILURES - used)

    async def _fail(self, chat_id: int, reason: str) -> VerifyResult:
        used = await asyncio.to_thread(
            self._repo.add_failure, chat_id, self._today().isoformat()
        )
        left = max(0, MAX_DAILY_FAILURES - used)
        if left == 0:
            return VerifyResult(False, f"{reason}\n{LOCKED_TEXT}")
        return VerifyResult(False, f"{reason}\nالمحاولات المتبقية اليوم: {left}")

    async def verify(
        self, telegram_id: int, empno: str, name: str, nid: str, chat_id: int | None = None
    ) -> VerifyResult:
        """Matches all three fields and links the Telegram account.

        Each wrong attempt counts against the chat; after MAX_DAILY_FAILURES in one
        day the chat is locked until the next day."""
        chat_id = telegram_id if chat_id is None else chat_id
        if await self.failures_left(chat_id) == 0:
            return VerifyResult(False, LOCKED_TEXT)

        empno_clean = parse_empno(empno)
        if empno_clean is None:
            return await self._fail(chat_id, "رقم العامل يجب أن يكون 4 أو 5 أرقام.")
        if not name.strip():
            return await self._fail(chat_id, "الاسم مطلوب.")
        nid_clean = clean_nid(nid)
        birth = parse_nid(nid_clean)
        if birth is None:
            return await self._fail(chat_id, "الرقم القومي غير صحيح. يجب أن يكون 14 رقماً.")

        minutes_left = await self._lock_remaining(empno_clean)
        if minutes_left:
            return VerifyResult(
                False,
                f"هذا الرقم الوظيفي مقفل مؤقتاً بعد محاولات خاطئة متكررة. "
                f"حاول بعد {minutes_left} دقيقة أو راجع المسؤول.",
            )

        mismatch = "البيانات غير متطابقة مع السجل. تأكد من رقم العامل والاسم والرقم القومي."
        if await self._dir.count() == 0:
            if not self._matches_bootstrap(empno_clean, name, nid_clean):
                if not self._bootstrap:
                    return VerifyResult(False, NO_FILE_TEXT)
                return await self._fail_empno(chat_id, empno_clean, mismatch)
            employee_empno = normalize_empno(self._bootstrap[0])
        else:
            emp = await self._dir.get(empno_clean)
            if emp is None or first_name(name) != first_name(emp.name) or nid_clean != emp.nid:
                return await self._fail_empno(chat_id, empno_clean, mismatch)
            employee_empno = emp.empno

        if is_retired(birth, self._today()):
            return VerifyResult(False, "عذراً، لا يمكن الرد على من تقاعد.")

        owner = await asyncio.to_thread(self._repo.owner_of, employee_empno)
        if owner is not None and owner != telegram_id:
            return await self._fail_empno(
                chat_id, empno_clean, "هذا الرقم الوظيفي مرتبط بحساب آخر. راجع المسؤول."
            )

        await asyncio.to_thread(self._repo.save, telegram_id, employee_empno)
        await asyncio.to_thread(self._repo.clear_empno_failures, empno_clean)
        if owner is None:
            await self._announce_registration(employee_empno, name)
        return VerifyResult(True, "تم التحقق من هويتك بنجاح. يمكنك الآن استخدام البوت.")

    async def _announce_registration(self, empno: str, typed_name: str) -> None:
        """Tells the administrators about a new registration and how many have joined."""
        emp = await self._dir.get(empno)
        name = (emp.name if emp and emp.name else "") or (
            self._bootstrap[1] if self._bootstrap and normalize_empno(self._bootstrap[0]) == empno else ""
        ) or typed_name
        registered = await asyncio.to_thread(self._repo.count_verified)
        in_file = await self._dir.count()
        await self._alert(
            "✅ تسجيل جديد في البوت\n"
            f"👤 {name} - {empno}\n"
            f"👥 عدد العاملين المسجلين حتى الآن: {registered}"
            + (f" من {in_file} في ملف الموظفين" if in_file else "")
        )

    def _matches_bootstrap(self, empno: str, name: str, nid_clean: str) -> bool:
        if not self._bootstrap:
            return False
        b_empno, b_name, b_nid = self._bootstrap
        return (
            normalize_empno(empno) == normalize_empno(b_empno)
            and first_name(name) == first_name(b_name)
            and nid_clean == clean_nid(b_nid)
        )

    async def is_active(self, telegram_id: int) -> bool:
        """True only if the account is linked AND the employee is still on file and not retired."""
        empno = await asyncio.to_thread(self._repo.empno_of, telegram_id)
        if not empno:
            return False
        emp = await self._dir.get(empno)
        if emp is None:
            return False
        birth = parse_nid(emp.nid)
        return birth is not None and not is_retired(birth, self._today())

    async def profile(self, telegram_id: int) -> tuple[str, str] | None:
        """(name, empno) of a verified employee, or None (e.g. an administrator not in the file)."""
        empno = await asyncio.to_thread(self._repo.empno_of, telegram_id)
        if not empno:
            return None
        emp = await self._dir.get(empno)
        return (emp.name, emp.empno) if emp and emp.name else None

    async def is_uploader(self, telegram_id: int) -> bool:
        if not self._uploader:
            return False
        empno = await asyncio.to_thread(self._repo.empno_of, telegram_id)
        return empno is not None and normalize_empno(empno) == self._uploader

    async def replace_directory(self, data: bytes) -> UploadResult:
        return await self._dir.replace(data)
