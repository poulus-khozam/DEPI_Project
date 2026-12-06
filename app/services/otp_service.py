"""Sends one-time passwords from the company website to employees through the bot.

The website calls the HTTP API (app/api/otp_server.py) with the employee number and the
6-digit code only. The message text is fixed here ("<OTP_HEADER>: <code>"): the caller cannot
change it. The bot delivers it to the Telegram account that the employee verified.

Rules, all enforced here and not left to the caller:
- Only a 6-digit code is accepted and the text around it is fixed, so a leaked API key
  cannot be used to send free text.
- Only a verified employee can receive it (the bot needs the employee's Telegram account).
- At most OTP_MAX_PER_WINDOW messages per employee in OTP_WINDOW_SECONDS.
- The code is never written to the logs and is hidden in the admin-group copy."""
from __future__ import annotations

import asyncio
import logging
import re
import time
from collections import defaultdict, deque
from enum import Enum

from app.services.employee_lookup import EmployeeLookup
from app.services.identity import normalize_empno, normalize_name, to_ascii

log = logging.getLogger("rag-bot")

OTP_HEADER = "بوابة النصر للبترول OTP"
MAX_PER_WINDOW = 5
WINDOW_SECONDS = 600

# Compared after normalize_name(): ة/ه, أ/إ/آ/ا and letter case do not matter.
_HEADER_NORMALIZED = normalize_name(OTP_HEADER)
_CODE = re.compile(r"\d{6}")


class OtpResult(Enum):
    SENT = "sent"
    BAD_OTP = "bad_otp"
    BAD_EMPNO = "bad_empno"
    NOT_REGISTERED = "not_registered"
    RATE_LIMITED = "rate_limited"
    DELIVERY_FAILED = "delivery_failed"


def is_otp_message(text: str) -> bool:
    """True for a message that starts with the OTP header (used to hide the code from the mirror)."""
    return normalize_name(text or "").startswith(_HEADER_NORMALIZED)


def build_message(code: str) -> str:
    return f"{OTP_HEADER}: {code}"


class OtpService:
    def __init__(
        self,
        employees: EmployeeLookup,
        send,  # async (telegram_id: int, text: str) -> None, raises when delivery fails
        *,
        max_per_window: int = MAX_PER_WINDOW,
        window_seconds: float = WINDOW_SECONDS,
        clock=time.monotonic,
    ) -> None:
        self._employees = employees
        self._send = send
        self._max = max_per_window
        self._window = window_seconds
        self._clock = clock
        self._recent: dict[str, deque[float]] = defaultdict(deque)

    def _allow(self, empno: str) -> bool:
        now = self._clock()
        sent = self._recent[empno]
        while sent and now - sent[0] > self._window:
            sent.popleft()
        if len(sent) >= self._max:
            return False
        sent.append(now)
        return True

    async def send_otp(self, empno_raw: str, otp_raw: str) -> OtpResult:
        code = to_ascii(str(otp_raw or "")).strip()
        if not _CODE.fullmatch(code):
            return OtpResult.BAD_OTP
        digits = to_ascii(empno_raw or "")
        if not (digits.isdigit() and 4 <= len(normalize_empno(digits)) <= 5):
            return OtpResult.BAD_EMPNO
        empno = normalize_empno(digits)

        emp = await asyncio.to_thread(self._employees.get, empno)
        if emp is None or not emp.telegram_id:
            return OtpResult.NOT_REGISTERED
        if not self._allow(empno):
            return OtpResult.RATE_LIMITED
        try:
            await self._send(emp.telegram_id, build_message(code))
        except Exception as e:  # blocked the bot, deleted the chat, Telegram down...
            log.warning("otp delivery to empno=%s failed: %s", empno, type(e).__name__)
            return OtpResult.DELIVERY_FAILED
        return OtpResult.SENT
