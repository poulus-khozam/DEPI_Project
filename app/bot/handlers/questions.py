import asyncio
import logging

from telegram import Update
from telegram.constants import ChatAction
from telegram.ext import ContextTypes

from app.bot.formatting import answer_footer, answer_text, reply_long
from app.bot.membership import is_form_member
from app.domain.models import NOT_FOUND_MSG, AnswerStatus
from app.services.qa_service import QAService
from app.services.reception_service import ReceptionService, context_key, mentions_reception

log = logging.getLogger("rag-bot")


class QuestionHandlers:
    def __init__(
        self,
        qa: QAService,
        form_group_id: int = 0,
        reception: ReceptionService | None = None,
        mirror=None,
    ) -> None:
        self._mirror = mirror
        self._qa = qa
        self._form_group_id = form_group_id
        self._reception = reception

    async def on_question(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        question = (update.message.text or "").strip()
        if not question:
            return

        await update.message.chat.send_action(ChatAction.TYPING)
        try:
            user = update.effective_user
            # Form data and room-group data are answered to the room group's members only.
            member = await is_form_member(
                context.bot, self._form_group_id, user.id if user else None
            )
            # Reception questions get today's duty and contacts as extra context.
            extra, key = "", ""
            if self._reception and mentions_reception(question):
                extra = await asyncio.to_thread(self._reception.context_text, None, question)
                key = context_key(extra)
            answer = await self._qa.ask(
                update.effective_chat.id, question, member, extra_context=extra, context_key=key
            )
        except Exception:
            log.exception("question failed")
            await update.message.reply_text("حدث خطأ أثناء توليد الإجابة، حاول مرة أخرى.")
            return

        if answer.status is AnswerStatus.EMPTY_KB:
            await update.message.reply_text(
                "لا توجد معلومات محفوظة بعد. أرسل ملفاً أو استخدم /add أولاً."
            )
        elif answer.status is AnswerStatus.NOT_FOUND:
            await update.message.reply_text(NOT_FOUND_MSG)
        else:
            if self._mirror:
                self._mirror.set_footer(update.effective_chat.id, answer_footer(answer))
            await reply_long(update, answer_text(answer))
