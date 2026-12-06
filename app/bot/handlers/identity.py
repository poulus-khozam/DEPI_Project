import logging

from telegram import (
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    KeyboardButton,
    ReplyKeyboardMarkup,
    ReplyKeyboardRemove,
    Update,
    WebAppInfo,
)
from telegram.ext import ContextTypes

from app.bot.handlers.basic import topics_keyboard, welcome_text
from app.services.identity import LOCKED_TEXT, IdentityService

log = logging.getLogger("rag-bot")

VIDEO_BUTTON_TEXT = "🎬 شاهد الفيديو التعريفي"
VIDEO_TEXT = "🎬 فيديو يشرح فكرة البوت وطريقة استخدامه:"

PROMPT = (
    "لاستخدام البوت يجب التحقق من هويتك أولاً.\n"
    "اضغط الزر بالأسفل، وأدخل رقم العامل والاسم والرقم القومي."
)
NO_FORM_TEXT = "استمارة التحقق غير مفعّلة حالياً. راجع المسؤول."
MAX_FILE_BYTES = 5 * 1024 * 1024


async def send_private_link(update: Update, context: ContextTypes.DEFAULT_TYPE, payload: str) -> None:
    """Telegram allows web app buttons only in private chats, so groups get a link to the bot."""
    url = f"https://t.me/{context.bot.username}?start={payload}"
    await update.message.reply_text(
        "هذه الخدمة تُفتح في المحادثة الخاصة مع البوت فقط. اضغط الرابط:",
        reply_markup=InlineKeyboardMarkup(
            [[InlineKeyboardButton("فتح المحادثة الخاصة مع البوت", url=url)]]
        ),
    )


class IdentityHandlers:
    def __init__(
        self, identity: IdentityService, admins: frozenset[int], form_url: str = "", video_url: str = ""
    ) -> None:
        self._identity = identity
        self._admins = admins
        self._form_url = form_url
        self._video_url = video_url

    def _keyboard(self, left: int) -> ReplyKeyboardMarkup:
        sep = "&" if "?" in self._form_url else "?"
        url = f"{self._form_url}{sep}left={left}"
        rows = [[KeyboardButton("التحقق من الهوية 🪪", web_app=WebAppInfo(url=url))]]
        if self._video_url:
            rows.append([KeyboardButton(VIDEO_BUTTON_TEXT)])
        return ReplyKeyboardMarkup(rows, resize_keyboard=True)

    async def on_video(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        """Open to everyone, verified or not: the intro video is meant for people who just arrived."""
        if not self._video_url or update.message is None:
            return
        await update.message.reply_text(
            VIDEO_TEXT,
            reply_markup=InlineKeyboardMarkup(
                [[InlineKeyboardButton("▶️ مشاهدة الفيديو", url=self._video_url)]]
            ),
        )

    async def on_unverified(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        """Every command or message from an unverified user ends here (including /start)."""
        msg = update.effective_message
        if msg is None:
            return
        if update.effective_chat.type != "private":
            await send_private_link(update, context, "start")
            return
        await self._offer_form(update)

    async def _offer_form(self, update: Update) -> None:
        msg = update.effective_message
        left = await self._identity.failures_left(update.effective_chat.id)
        if left <= 0:
            await msg.reply_text(LOCKED_TEXT, reply_markup=ReplyKeyboardRemove())
            return
        if not self._form_url:
            await msg.reply_text(NO_FORM_TEXT)
            return
        await msg.reply_text(PROMPT, reply_markup=self._keyboard(left))

    async def on_verify_submit(self, update: Update, context: ContextTypes.DEFAULT_TYPE, payload: dict):
        """Data from webapp/verify.html. Never trusts the page: everything is checked again here."""
        msg = update.effective_message
        user = update.effective_user
        if msg is None or user is None:
            return
        if update.effective_chat.type != "private":
            await msg.reply_text("التحقق يتم في المحادثة الخاصة مع البوت فقط.")
            return
        if user.id in self._admins or await self._identity.is_active(user.id):
            await msg.reply_text("أنت مسجّل بالفعل.", reply_markup=ReplyKeyboardRemove())
            return

        def field(key: str) -> str:
            value = payload.get(key)
            return value.strip() if isinstance(value, str) else ""

        try:
            result = await self._identity.verify(
                user.id, field("empno"), field("name"), field("nid"), update.effective_chat.id
            )
        except Exception:
            log.exception("identity verification failed")
            await msg.reply_text("حدث خطأ أثناء التحقق. حاول مرة أخرى.")
            return

        if result.ok:
            await msg.reply_text(result.message, reply_markup=ReplyKeyboardRemove())
            profile = await self._identity.profile(user.id)
            name, empno = profile or (user.full_name, "")
            await msg.reply_text(welcome_text(name, empno), reply_markup=topics_keyboard())
            return
        left = await self._identity.failures_left(update.effective_chat.id)
        if left > 0 and self._form_url:
            await msg.reply_text(result.message, reply_markup=self._keyboard(left))
        else:
            await msg.reply_text(result.message, reply_markup=ReplyKeyboardRemove())

    async def can_upload(self, update: Update) -> bool:
        """Administrators, and the uploader employee, may replace the employee file."""
        user = update.effective_user
        if user is None:
            return False
        return user.id in self._admins or await self._identity.is_uploader(user.id)

    async def on_employee_file(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        if update.effective_chat.type != "private":
            await update.message.reply_text("يُرفع ملف الموظفين في المحادثة الخاصة فقط.")
            return
        if not await self.can_upload(update):
            await update.message.reply_text("رفع ملف الموظفين مسموح للمسؤول فقط.")
            return
        doc = update.message.document
        if doc.file_size and doc.file_size > MAX_FILE_BYTES:
            await update.message.reply_text("الملف أكبر من الحد المسموح (5 ميجابايت).")
            return
        try:
            tg_file = await doc.get_file()
            data = bytes(await tg_file.download_as_bytearray())
            result = await self._identity.replace_directory(data)
        except ValueError as e:
            await update.message.reply_text(f"تعذر قراءة الملف: {e}")
            return
        except Exception:
            log.exception("employee file upload failed")
            await update.message.reply_text("حدث خطأ أثناء حفظ الملف.")
            return
        # Never echo the content: the file holds national IDs.
        await update.message.reply_text(
            f"تم تحديث ملف الموظفين. عدد العاملين: {result.valid}"
            + (f"\nتم تجاهل {result.skipped} صف غير صالح (اسم أو رقم قومي ناقص أو مكرر)." if result.skipped else "")
            + "\nالملف السابق استُبدل بالكامل."
        )
