"""Uploading the reception roster: a CSV with the columns group,name,phone, sent by an uploader."""
from __future__ import annotations

import asyncio
import logging

from telegram import Update

from app.services.reception_service import ReceptionService

log = logging.getLogger("rag-bot")
MAX_FILE_BYTES = 5 * 1024 * 1024


class ReceptionHandlers:
    def __init__(self, reception: ReceptionService) -> None:
        self._reception = reception

    async def try_upload(self, update: Update) -> bool:
        """Stores the file if it is a reception roster. Returns False for any other CSV."""
        doc = update.message.document
        if doc.file_size and doc.file_size > MAX_FILE_BYTES:
            return False
        try:
            tg_file = await doc.get_file()
            data = bytes(await tg_file.download_as_bytearray())
        except Exception:
            log.exception("reception file download failed")
            await update.message.reply_text("حدث خطأ أثناء تحميل الملف.")
            return True
        if not ReceptionService.is_contacts_file(data):
            return False
        try:
            result = await asyncio.to_thread(self._reception.replace_from_csv, data)
        except ValueError as e:
            await update.message.reply_text(f"تعذر قراءة ملف الاستقبال: {e}")
            return True
        except Exception:
            log.exception("reception roster save failed")
            await update.message.reply_text("حدث خطأ أثناء حفظ ملف الاستقبال.")
            return True
        text = f"تم حفظ الأرقام في قاعدة البيانات. عدد الصفوف المحفوظة: {result.valid}"
        if result.skipped:
            text += f"\nتم تجاهل {result.skipped} صف غير صالح (مجموعة خارج 1-4 أو اسم/رقم ناقص)."
        text += f"\nالفئات المحدّثة: {'، '.join(result.categories)}."
        await update.message.reply_text(text)
        return True
