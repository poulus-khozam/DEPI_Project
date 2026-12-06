import logging

from app.domain.models import Hit, LLMResult

log = logging.getLogger("rag-bot")


class PromptAuditor:
    """Logs every request/response exchanged with the LLM (when enabled)."""

    def __init__(self, enabled: bool, model: str) -> None:
        self._enabled = enabled
        self._model = model

    def log_retrieval(
        self, chat_id: int, question: str, hits: list[Hit], threshold: float
    ) -> None:
        """Every passage the search returned, with its distance to the question and whether
        it passed the threshold (✔ is sent to the model, ✘ is dropped)."""
        if not self._enabled:
            return
        lines = [
            f"===== نتيجة البحث | chat={chat_id} | عدد المقاطع={len(hits)} | العتبة={threshold} =====",
            f"السؤال: {question}",
        ]
        for n, h in enumerate(hits, 1):
            mark = "✔" if h.distance <= threshold else "✘"
            preview = h.text.replace("\n", " ")[:120]
            lines.append(f"  {mark} #{n:<2} {h.distance:.3f} | {h.source} | {preview}")
        log.info("\n".join(lines))

    def log_request(
        self, chat_id: int, question: str, hits: list[Hit], full_prompt: str
    ) -> None:
        if not self._enabled:
            return
        lines = [
            f"===== طلب إلى LLM | chat={chat_id} | model={self._model} =====",
            f"السؤال: {question}",
            f"المقاطع المرسلة ({len(hits)}) — المسافة | المصدر | بداية النص:",
        ]
        for n, h in enumerate(hits, 1):
            preview = h.text.replace("\n", " ")[:90]
            lines.append(f"  #{n} {h.distance:.3f} | {h.source} | {preview}")
        lines.append(f"--- الـ prompt الكامل ({len(full_prompt)} حرف) ---")
        lines.append(full_prompt)
        lines.append("=" * 50)
        log.info("\n".join(lines))

    def log_response(self, result: LLMResult) -> None:
        if not self._enabled:
            return
        log.info(
            "===== رد LLM | دخل %d + خرج %d = %d توكن =====\n%s\n%s",
            result.prompt_tokens,
            result.completion_tokens,
            result.total_tokens,
            result.answer.strip(),
            "=" * 50,
        )

    def log_task_step(
        self,
        chat_id: int,
        step: int,
        instruction: str,
        prompt: str,
        raw_answer: str,
        done: bool,
        message: str,
    ) -> None:
        """One task turn: what went to the LLM, what came back, what the bot sends the user."""
        if not self._enabled:
            return
        log.info(
            "\n".join(
                [
                    f"===== مهمة | chat={chat_id} | خطوة {step} | model={self._model} =====",
                    f"الطلب الأصلي: {instruction}",
                    f"--- البرومبت المرسل إلى LLM ({len(prompt)} حرف) ---",
                    prompt,
                    "--- الرد الخام من LLM ---",
                    raw_answer.strip(),
                    f"--- القرار بعد التحليل: done={done} ---",
                    "--- الرسالة التي ستعود للمستخدم ---",
                    message,
                    "=" * 50,
                ]
            )
        )
