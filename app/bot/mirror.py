"""Copies private conversations to the admin log group, one message per exchange.

Each exchange (the person's message and the bot's reply) is posted as a single message:
chat id, employee name and number, the question, then the answer.
Documents and web-app forms are never copied: they can contain national IDs."""
from __future__ import annotations

import logging
from dataclasses import dataclass

from telegram import Update
from telegram.ext import ContextTypes, ExtBot

from app.services.otp_service import is_otp_message

log = logging.getLogger("rag-bot")

MAX_QUESTION_CHARS = 1200
MAX_REPLY_CHARS = 2400  # Telegram's limit is 4096; the rest is the header


@dataclass
class _Pending:
    question: str
    telegram_name: str


class ConversationMirror:
    def __init__(self, log_chat_id: int, is_trusted=None, profile=None) -> None:
        self._log_chat_id = log_chat_id
        self._is_trusted = is_trusted  # async (update) -> bool
        self._profile = profile  # async (user_id) -> (name, empno) | None
        self._pending: dict[int, _Pending] = {}
        self._footers: dict[int, str] = {}  # admin-only notes (tokens / cache) per chat

    def set_footer(self, chat_id: int, footer: str) -> None:
        """Adds a note to the admin copy of the next reply; the member never sees it."""
        if footer:
            self._footers[chat_id] = footer
        else:
            self._footers.pop(chat_id, None)

    async def on_incoming(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        """Remembers the question; it is posted together with the bot's reply."""
        chat_id = update.effective_chat.id
        msg = update.message
        if not self._log_chat_id or chat_id == self._log_chat_id or msg is None:
            return
        self._pending.pop(chat_id, None)
        self._footers.pop(chat_id, None)
        if msg.document or msg.web_app_data:
            return
        if self._is_trusted and not await self._is_trusted(update):
            return
        user = update.effective_user
        text = msg.text or msg.caption or "[رسالة غير نصية]"
        self._pending[chat_id] = _Pending(
            text[:MAX_QUESTION_CHARS], (user.full_name if user else "") or ""
        )

    async def compose_otp(self, chat_id: int) -> str:
        """Audit line for an OTP sent by the website API. The code is never copied."""
        name, empno = "", ""
        if self._profile:
            found = await self._profile(chat_id)
            if found:
                name, empno = found
        who = " - ".join(x for x in (name, empno) if x) or "غير معروف"
        return f"🔐 أُرسل رمز OTP من بوابة النصر للبترول إلى العامل: {who} (الرمز مخفي)"

    async def compose(self, chat_id: int, reply: str) -> str:
        """The single admin-group message for a bot reply in a private chat."""
        pending = self._pending.pop(chat_id, None)
        name, empno = "", ""
        if self._profile:
            found = await self._profile(chat_id)
            if found:
                name, empno = found
        if not name and pending:
            name = pending.telegram_name  # administrators may not be in the employee file
        who = " - ".join(x for x in (name, empno) if x) or "غير معروف"
        lines = [f"💬 رقم المحادثة: {chat_id}", f"👤 العامل: {who}"]
        if pending:
            lines += ["", "❓ السؤال:", pending.question]
        lines += ["", "🤖 الرد:" if pending else "🤖 رسالة من البوت:", reply[:MAX_REPLY_CHARS]]
        footer = self._footers.pop(chat_id, "")
        if footer:
            lines += ["", footer]
        return "\n".join(lines)


class MirroredBot(ExtBot):
    def __init__(self, token: str, log_chat_id: int, is_trusted=None, mirror: ConversationMirror | None = None) -> None:
        super().__init__(token=token)
        self._log_chat_id = log_chat_id
        self._is_trusted = is_trusted  # async (user_id) -> bool
        self._mirror = mirror

    async def _post(self, endpoint, data=None, **kwargs):
        result = await super()._post(endpoint, data, **kwargs)
        if endpoint == "sendMessage" and self._log_chat_id and data and self._mirror:
            chat_id = data.get("chat_id")
            # Private chats have positive ids; groups are negative, so they are not copied.
            if isinstance(chat_id, int) and chat_id > 0 and chat_id != self._log_chat_id:
                if self._is_trusted and not await self._is_trusted(chat_id):
                    return result  # unverified users may have typed a national ID
                try:
                    sent = str(data.get("text", ""))
                    if is_otp_message(sent):
                        text = await self._mirror.compose_otp(chat_id)  # keeps the pending question intact
                    else:
                        text = await self._mirror.compose(chat_id, sent)
                    await super()._post("sendMessage", {"chat_id": self._log_chat_id, "text": text})
                except Exception:
                    log.exception("mirror of exchange failed")
        return result
