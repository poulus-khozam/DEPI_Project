import logging

from telegram import KeyboardButton, ReplyKeyboardMarkup, Update
from telegram.constants import ChatAction
from telegram.ext import ContextTypes

from app.services.knowledge_service import SHARED_CHAT_ID, KnowledgeService

log = logging.getLogger("rag-bot")

# أضف موضوعات جديدة هنا (سطر لكل موضوع) وستظهر في رسالة الترحيب.
# (ما يظهر في رسالة الترحيب، الرسالة التي يرسلها الزر عند الضغط)
TOPICS = [
    ("أرقام الاستقبال بالعيادة", "أرقام الاستقبال بالعيادة"),
    ("سيارة الإسعاف", "ارقام لطلب سيارة الاسعاف"),
]


def topics_keyboard() -> ReplyKeyboardMarkup:
    """Each topic is a button; pressing it sends the topic text as the user's message."""
    return ReplyKeyboardMarkup(
        [[KeyboardButton(message)] for _, message in TOPICS], resize_keyboard=True
    )


def welcome_text(name: str, empno: str) -> str:
    who = " - ".join(x for x in (name, empno) if x)
    topics = "\n".join(f"{i}) {label}" for i, (label, _) in enumerate(TOPICS, 1))
    return (
        f"مرحباً! {who}\n"
        "أنا بوت يجيب من المعلومات والخدمات المعتمدة.\n"
        "اسألني في الموضوعات التالية:\n"
        f"{topics}"
    )


NOT_ALLOWED = "إضافة المعلومات متاحة من مجموعات الطوارئ المعتمدة فقط."


class BasicHandlers:
    def __init__(self, knowledge: KnowledgeService, emergency_ids: frozenset[int], identity=None, form_group_id: int = 0
    ) -> None:
        self._knowledge = knowledge
        self._emergency = emergency_ids
        self._identity = identity
        self._form_group_id = form_group_id

    def is_emergency(self, update: Update) -> bool:
        return update.effective_chat.id in self._emergency

    async def start(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        user = update.effective_user
        profile = await self._identity.profile(user.id) if self._identity and user else None
        # Administrators may not be in the employee file: fall back to their Telegram name.
        name, empno = profile or ((user.full_name if user else ""), "")
        await update.message.reply_text(
            welcome_text(name, empno), reply_markup=topics_keyboard()
        )

    async def chatid(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        await update.message.reply_text(f"رقم هذه المحادثة: {update.effective_chat.id}")

    async def add(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        if not self.is_emergency(update):
            await update.message.reply_text(NOT_ALLOWED)
            return
        text = (update.message.text or "").partition(" ")[2].strip()
        if not text:
            await update.message.reply_text(
                "اكتب النص بعد الأمر، مثال:\n/add النص الذي تريد حفظه"
            )
            return
        await update.message.chat.send_action(ChatAction.TYPING)
        try:
            n = await self._knowledge.add_text(
                SHARED_CHAT_ID, text, "نص مباشر", update.effective_chat.id == self._form_group_id
            )
            await update.message.reply_text(f"تمت الإضافة ({n} مقطع). يمكنك الآن السؤال.")
        except Exception:
            log.exception("add failed")
            await update.message.reply_text("حدث خطأ أثناء حفظ النص.")

    async def status(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        n = await self._knowledge.count(SHARED_CHAT_ID)
        await update.message.reply_text(f"عدد المقاطع المشتركة المحفوظة: {n}")

    async def clear(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        if not self.is_emergency(update):
            await update.message.reply_text(NOT_ALLOWED)
            return
        await self._knowledge.clear(SHARED_CHAT_ID)
        await update.message.reply_text("تم حذف كل المعلومات المشتركة.")
