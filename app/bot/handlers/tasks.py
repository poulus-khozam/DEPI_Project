import logging

from telegram import Update
from telegram.constants import ChatAction
from telegram.ext import ContextTypes

from app.bot.formatting import reply_long
from app.bot.membership import is_form_member
from app.services.task_service import TaskService

log = logging.getLogger("rag-bot")

USAGE = (
    "اكتب الطلب بعد الأمر، مثال:\n"
    "/task أرسل تنبيهاً لجميع الشركات حسب بيانات المناوبة\n"
    "سأسألك عما ينقص قبل التنفيذ. لإلغاء المهمة أرسل /cancel"
)


class TaskHandlers:
    def __init__(self, tasks: TaskService, form_group_id: int = 0) -> None:
        self._tasks = tasks
        self._form_group_id = form_group_id

    async def _member(self, update: Update, context: ContextTypes.DEFAULT_TYPE | None) -> bool:
        user = update.effective_user
        bot = context.bot if context else update.message.get_bot()
        return await is_form_member(bot, self._form_group_id, user.id if user else None)

    async def start(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        instruction = (update.message.text or "").partition(" ")[2].strip()
        if not instruction:
            await update.message.reply_text(USAGE)
            return
        chat_id = update.effective_chat.id
        member = await self._member(update, context)
        await self._run(update, lambda: self._tasks.start(chat_id, instruction, member))

    async def cancel(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        if self._tasks.cancel(update.effective_chat.id):
            await update.message.reply_text("تم إلغاء المهمة الحالية.")
        else:
            await update.message.reply_text("لا توجد مهمة نشطة.")

    async def try_continue(self, update: Update) -> bool:
        """Routes a plain text message to the active task. Returns True if consumed."""
        chat_id = update.effective_chat.id
        if not self._tasks.is_active(chat_id):
            return False
        text = (update.message.text or "").strip()
        if text:
            member = await self._member(update, None)
            await self._run(update, lambda: self._tasks.reply(chat_id, text, member))
        return True

    async def _run(self, update: Update, call):
        await update.message.chat.send_action(ChatAction.TYPING)
        try:
            turn = await call()
        except Exception:
            log.exception("task step failed")
            await update.message.reply_text("حدث خطأ أثناء تنفيذ المهمة. أرسل /cancel ثم حاول مجدداً.")
            return
        if turn.done:
            await reply_long(update, f"✅ {turn.text}")
        else:
            await reply_long(update, f"❓ {turn.text}\n\n(لإلغاء المهمة أرسل /cancel)")
