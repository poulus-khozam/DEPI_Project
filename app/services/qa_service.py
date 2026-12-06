"""The question-answering pipeline: resolve dates -> cache -> retrieve -> generate -> cache.

Questions with relative day words ("اليوم", "امبارح"...) skip the cache entirely,
both reading and writing, because their answer changes from day to day."""
from __future__ import annotations

import asyncio
import logging
from datetime import date, datetime
from zoneinfo import ZoneInfo

from app.domain.interfaces import LLM, AnswerCache, Embedder, KnowledgeBase
from app.domain.models import Answer, AnswerStatus, Hit, UsageInfo
from app.services.date_resolver import resolve_relative_dates, today_line
from app.services.prompt_audit import PromptAuditor
from app.services.knowledge_service import SHARED_CHAT_ID
from app.services.retrieval import search_scoped, total_count
from app.services.usage_tracker import UsageTracker

log = logging.getLogger("rag-bot")

PROMPT_TEMPLATE = (
    "أنت مساعد يجيب عن الأسئلة بالاعتماد فقط على السياق التالي. "
    "أجب بنفس لغة السؤال وبشكل واضح ومختصر. "
    "إذا لم تجد الإجابة في السياق فقل إن المعلومة غير موجودة في المصادر المضافة.\n"
    "{today}\n"
    "إذا ورد في السؤال تاريخ بين قوسين بعد كلمة نسبية مثل اليوم أو أمس فاعتمد ذلك التاريخ، "
    "واذكر التاريخ في إجابتك صراحة.\n\n"
    "السياق:\n{context}\n\nالسؤال: {question}\n\nالإجابة:"
)


class QAService:
    def __init__(
        self,
        embedder: Embedder,
        kb: KnowledgeBase,
        cache: AnswerCache,
        llm: LLM,
        usage: UsageTracker,
        auditor: PromptAuditor,
        top_k: int,
        score_threshold: float,
        cache_threshold: float,
        tz: ZoneInfo,
    ) -> None:
        self._embedder = embedder
        self._kb = kb
        self._cache = cache
        self._llm = llm
        self._usage = usage
        self._auditor = auditor
        self._top_k = top_k
        self._score_threshold = score_threshold
        self._cache_threshold = cache_threshold
        self._tz = tz

    async def ask(
        self,
        chat_id: int,
        question: str,
        allow_restricted: bool = False,
        extra_context: str = "",
        context_key: str = "",
    ) -> Answer:
        """`allow_restricted`: the asker is in the emergency room group (forms and room data).
        `extra_context`: live facts (e.g. who is on duty now). Such answers are cached only when
        `context_key` is given, and are then shared by every chat: the key identifies the facts,
        so the cached answer is reused only while those facts are unchanged."""
        today: date = datetime.now(self._tz).date()
        live = bool(extra_context)
        # Answers built from live facts are the same for everyone, so they live in the shared cache.
        cache_chat = SHARED_CHAT_ID if live else chat_id
        # The date is part of the key, so a cached answer never carries over to another day.
        key = f"{today:%Y-%m-%d}|{context_key}" if live and context_key else ""
        generation = self._cache.generation(cache_chat)
        resolved = resolve_relative_dates(question, today)
        # A relative day word ("غدا") is safe to cache only with a live context: its key holds the
        # asked date and the shift data, and the question text carries the resolved date.
        cacheable = bool(key) if live else not resolved.has_relative
        query = resolved.text

        vec = await asyncio.to_thread(self._embedder.embed_query, query)

        if cacheable:
            cached = await asyncio.to_thread(
                self._cache.find, cache_chat, vec, self._cache_threshold, allow_restricted, key
            )
            if cached:
                return Answer(AnswerStatus.CACHED, cached.answer, cached.sources)

        total = await asyncio.to_thread(total_count, self._kb, chat_id)
        if total == 0 and not extra_context:
            return Answer(AnswerStatus.EMPTY_KB)

        relevant: list[Hit] = []
        if total:
            hits = await asyncio.to_thread(
                search_scoped, self._kb, chat_id, vec, self._top_k, allow_restricted
            )
            self._auditor.log_retrieval(chat_id, query, hits, self._score_threshold)
            relevant = [h for h in hits if h.distance <= self._score_threshold]
        if not relevant and not extra_context:
            return Answer(AnswerStatus.NOT_FOUND)

        return await self._generate(
            chat_id, query, vec, relevant, today, cacheable, generation, extra_context,
            cache_chat, key,
        )

    async def _generate(
        self,
        chat_id: int,
        question: str,
        vec: list[float],
        hits: list[Hit],
        today: date,
        cacheable: bool,
        generation: int,
        extra_context: str = "",
        cache_chat: int | None = None,
        key: str = "",
    ) -> Answer:
        cache_chat = chat_id if cache_chat is None else cache_chat
        parts = ([extra_context] if extra_context else []) + [h.text for h in hits]
        context = "\n\n".join(parts)
        prompt = PROMPT_TEMPLATE.format(
            today=today_line(today), context=context, question=question
        )
        self._auditor.log_request(chat_id, question, hits, prompt)

        result = await self._llm.complete(prompt)
        self._auditor.log_response(result)

        session_tokens, session_questions = self._usage.record(
            chat_id, result.total_tokens
        )
        usage = UsageInfo(
            prompt_tokens=result.prompt_tokens,
            completion_tokens=result.completion_tokens,
            total_tokens=result.total_tokens,
            remaining_requests=result.remaining_requests,
            remaining_tokens=result.remaining_tokens,
            session_tokens=session_tokens,
            session_questions=session_questions,
        )

        text = result.answer.strip()
        sources = tuple(dict.fromkeys(h.source for h in hits))
        # Skip caching if the knowledge changed while the model was answering.
        if text and cacheable and self._cache.generation(cache_chat) == generation:
            await self._try_cache(
                cache_chat, question, text, vec, sources, any(h.restricted for h in hits), key
            )
        return Answer(AnswerStatus.ANSWERED, text, sources, usage)

    async def _try_cache(
        self, chat_id, question, text, vec, sources, restricted=False, key=""
    ) -> None:
        try:
            await asyncio.to_thread(
                self._cache.save, chat_id, question, text, vec, sources, restricted, key
            )
        except Exception:
            log.exception("cache save failed")
