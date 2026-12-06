import asyncio
import logging

from telegram import Update
from telegram.constants import ChatAction
from telegram.ext import ContextTypes

from app.parsing.registry import ParserRegistry
from app.services.knowledge_service import SHARED_CHAT_ID, KnowledgeService

log = logging.getLogger("rag-bot")

SLOW_UPLOAD_ROWS = 60


class DocumentHandlers:
    def __init__(
        self,
        knowledge: KnowledgeService,
        parsers: ParserRegistry,
        max_file_mb: int,
        emergency_ids: frozenset[int],
        form_group_id: int = 0,
    ) -> None:
        self._knowledge = knowledge
        self._parsers = parsers
        self._max_file_mb = max_file_mb
        self._emergency = emergency_ids
        self._form_group_id = form_group_id

    async def on_document(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        if update.effective_chat.id not in self._emergency:
            await update.message.reply_text(
                "إضافة الملفات متاحة من مجموعات الطوارئ المعتمدة فقط."
            )
            return
        doc = update.message.document
        name = doc.file_name or "file"

        parser = self._parsers.for_filename(name)
        if parser is None:
            await update.message.reply_text("الصيغ المدعومة: PDF, TXT, MD, CSV")
            return
        if doc.file_size and doc.file_size > self._max_file_mb * 1024 * 1024:
            await update.message.reply_text(
                f"الملف كبير. الحد الأقصى {self._max_file_mb}MB."
            )
            return

        await update.message.chat.send_action(ChatAction.TYPING)
        try:
            tg_file = await doc.get_file()
            data = bytes(await tg_file.download_as_bytearray())

            chunks = await asyncio.to_thread(parser.parse, data)
            if not chunks:
                await update.message.reply_text(
                    "لم أجد نصاً في الملف (قد يكون PDF ممسوحاً ضوئياً كصور "
                    "أو ملفاً فارغاً)."
                )
                return
            if len(chunks) > SLOW_UPLOAD_ROWS:
                await update.message.reply_text(
                    f"جارٍ معالجة {len(chunks)} {parser.unit}، قد يستغرق ذلك دقيقة..."
                )

            # What the emergency room group adds is visible to its members only.
            restricted = update.effective_chat.id == self._form_group_id
            n = await self._knowledge.add_chunks(SHARED_CHAT_ID, chunks, name, restricted)
            await update.message.reply_text(
                f"تمت إضافة «{name}» ({n} {parser.unit}). اسألني الآن."
            )
        except Exception:
            log.exception("document failed")
            await update.message.reply_text("حدث خطأ أثناء معالجة الملف.")
