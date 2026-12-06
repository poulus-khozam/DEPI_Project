"""Turns service results into Telegram message text."""
from __future__ import annotations

from telegram import Update

from app.domain.models import (
    Answer,
    AnswerStatus,
    UsageInfo,
)

MAX_MESSAGE_LEN = 4000
_NOT_FOUND_MARKER = "غير موجودة في المصادر"


async def reply_long(update: Update, text: str) -> None:
    text = text.strip() or "لم أستطع توليد إجابة."
    for i in range(0, len(text), MAX_MESSAGE_LEN):
        await update.message.reply_text(text[i : i + MAX_MESSAGE_LEN])


def sources_line(sources: tuple[str, ...], answer: str) -> str:
    if not sources or _NOT_FOUND_MARKER in answer:
        return ""
    shown = "، ".join(sources[:5]) + (" …" if len(sources) > 5 else "")
    return f"\n\n📎 المصدر: {shown}"


def usage_text(u: UsageInfo) -> str:
    lines = [f"📊 التوكنز: دخل {u.prompt_tokens} + خرج {u.completion_tokens} = {u.total_tokens}"]
    if u.remaining_requests is not None:
        lines.append(f"المتبقي اليوم: {u.remaining_requests} طلب")
    if u.remaining_tokens is not None:
        lines.append(f"المتبقي هذه الدقيقة: {u.remaining_tokens} توكن")
    lines.append(f"مجموع جلستك: {u.session_tokens} توكن في {u.session_questions} سؤال")
    return "\n".join(lines)


def answer_text(answer: Answer) -> str:
    """Final message for the member: the answer and its sources only."""
    return answer.text.strip() + sources_line(answer.sources, answer.text)


def answer_footer(answer: Answer) -> str:
    """Token usage / cache note. Shown in the admins' group only, never to the member."""
    if answer.status is AnswerStatus.CACHED:
        return "💾 من الذاكرة المؤقتة — 0 توكن"
    if answer.usage is None:
        return ""
    return usage_text(answer.usage)
