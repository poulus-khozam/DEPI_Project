"""Telegram side of the agent: routes requests to it and handles the confirm buttons.

The agent runs for the admin group (ADMIN_LOG_CHAT_ID). With AGENT_FOR_ALL=1 it also answers
everyone else, but only with the read-only tools. A message to an employee is sent only after
a member of the admin group presses the confirm button."""
from __future__ import annotations

import logging

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.constants import ChatAction
from telegram.error import TelegramError
from telegram.ext import ContextTypes

from app.bot.formatting import reply_long
from app.bot.membership import is_form_member
from app.services.agent_service import AgentService, PendingSends

log = logging.getLogger("rag-bot")

CALLBACK_PREFIX = "ms"
MESSAGE_HEADER = "📩 رسالة من الإدارة:"
USAGE = "اكتب الطلب بعد الأمر، مثال:\n/agent أرسل إلى أحمد محمود: تأخر الوردية نصف ساعة"


def _callback(action: str, pending_id: str) -> str:
    return f"{CALLBACK_PREFIX}:{action}:{pending_id}"


class AgentHandlers:
    def __init__(
        self,
        agent: AgentService,
        pending: PendingSends,
        is_trusted,  # async (update) -> bool : administrator or verified employee
        admin_chat_id: int,
        form_group_id: int = 0,
        for_all: bool = False,
    ) -> None:
        self._agent = agent
        self._pending = pending
        self._is_trusted = is_trusted
        self._admin_chat_id = admin_chat_id
        self._form_group_id = form_group_id
        self._for_all = for_all

    def _is_admin_chat(self, chat_id: int) -> bool:
        return bool(self._admin_chat_id) and chat_id == self._admin_chat_id

    def handles(self, update: Update) -> bool:
        """True when the agent (not the plain question pipeline) answers this chat."""
        chat = update.effective_chat
        return chat is not None and (self._for_all or self._is_admin_chat(chat.id))

    async def on_text(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        await self._run(update, context, (update.message.text or "").strip())

    async def on_command(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        if not self.handles(update):
            await update.message.reply_text("هذا الأمر غير متاح في هذه المحادثة.")
            return
        text = (update.message.text or "").partition(" ")[2].strip()
        if not text:
            await update.message.reply_text(USAGE)
            return
        await self._run(update, context, text)

    async def _run(self, update: Update, context: ContextTypes.DEFAULT_TYPE, text: str):
        if not text:
            return
        user = update.effective_user
        chat_id = update.effective_chat.id
        await update.message.chat.send_action(ChatAction.TYPING)
        try:
            member = await is_form_member(context.bot, self._form_group_id, user.id if user else None)
            reply = await self._agent.run(
                chat_id,
                user.id if user else 0,
                text,
                is_admin=self._is_admin_chat(chat_id),
                allow_restricted=member,
            )
        except Exception:
            log.exception("agent failed")
            await update.message.reply_text("حدث خطأ أثناء تنفيذ الطلب، حاول مرة أخرى.")
            return
        await reply_long(update, reply.text)
        for item in reply.pending:
            keyboard = InlineKeyboardMarkup(
                [[
                    InlineKeyboardButton("✅ إرسال", callback_data=_callback("ok", item.id)),
                    InlineKeyboardButton("❌ إلغاء", callback_data=_callback("no", item.id)),
                ]]
            )
            await update.message.reply_text(
                f"📨 تأكيد إرسال رسالة\nإلى: {item.name} ({item.empno})\n\nنص الرسالة:\n{item.text}",
                reply_markup=keyboard,
            )

    async def on_callback(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        query = update.callback_query
        parts = (query.data or "").split(":")
        if len(parts) != 3 or parts[0] != CALLBACK_PREFIX or parts[1] not in ("ok", "no"):
            await query.answer()
            return
        _, action, pending_id = parts
        message = query.message
        # Only the admin group may confirm, and only a trusted member of it.
        if message is None or not self._is_admin_chat(message.chat.id) or not await self._is_trusted(update):
            await query.answer("غير مسموح.", show_alert=True)
            return
        item = self._pending.take(pending_id)
        if item is None:
            await query.answer("انتهت صلاحية هذا الطلب أو نُفّذ سابقاً.", show_alert=True)
            return
        await query.answer()
        who = query.from_user.full_name if query.from_user else ""
        original = message.text or ""
        if action == "no":
            await query.edit_message_text(f"{original}\n\n❌ أُلغي الإرسال بواسطة {who}.")
            return
        try:
            await context.bot.send_message(item.telegram_id, f"{MESSAGE_HEADER}\n{item.text}")
        except TelegramError as e:
            log.warning("agent message to empno=%s failed: %s", item.empno, e)
            await query.edit_message_text(
                f"{original}\n\n⚠️ تعذر الإرسال إلى {item.name}: قد يكون أوقف البوت أو لم يبدأ المحادثة معه."
            )
            return
        log.info("agent message sent to empno=%s confirmed by user=%s", item.empno, query.from_user.id)
        await query.edit_message_text(f"{original}\n\n✅ أُرسلت إلى {item.name} بتأكيد {who}.")
