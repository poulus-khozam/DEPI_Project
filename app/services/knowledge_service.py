"""Use cases around the knowledge base: add, replace, count, clear."""
from __future__ import annotations

import asyncio
import hashlib
import logging
import time

from app.domain.interfaces import AnswerCache, Embedder, KnowledgeBase
from app.parsing.chunker import TextChunker

log = logging.getLogger("rag-bot")

# Knowledge written by the emergency groups; every chat can read it.
SHARED_CHAT_ID = 0

BATCH_SIZE = 50
MAX_ATTEMPTS = 4


class KnowledgeService:
    def __init__(
        self,
        embedder: Embedder,
        kb: KnowledgeBase,
        cache: AnswerCache,
        chunker: TextChunker,
    ) -> None:
        self._embedder = embedder
        self._kb = kb
        self._cache = cache
        self._chunker = chunker

    # ---- async API (used by the bot layer) ----
    async def add_text(self, chat_id: int, text: str, source: str, restricted: bool = False) -> int:
        chunks = self._chunker.split(text)
        return await self.add_chunks(chat_id, chunks, source, restricted)

    async def add_chunks(
        self, chat_id: int, chunks: list[str], source: str, restricted: bool = False
    ) -> int:
        return await asyncio.to_thread(self._add_chunks, chat_id, chunks, source, None, restricted)

    async def replace_source(
        self,
        chat_id: int,
        source: str,
        chunks: list[str],
        group: str | None = None,
        restricted: bool = False,
    ) -> None:
        """Make `group` (default: `source`) reflect exactly `chunks`.

        `source` is the label shown with answers (it may name who entered the data);
        `group` is the stable key used to find and replace the previous version."""
        await asyncio.to_thread(self._replace_source, chat_id, source, chunks, group, restricted)

    async def count(self, chat_id: int) -> int:
        return await asyncio.to_thread(self._kb.count, chat_id)

    async def clear(self, chat_id: int) -> None:
        await asyncio.to_thread(self._kb.clear, chat_id)
        await asyncio.to_thread(self._invalidate, chat_id)

    # ---- blocking internals (run in a worker thread) ----
    def _add_chunks(
        self,
        chat_id: int,
        chunks: list[str],
        source: str,
        group: str | None = None,
        restricted: bool = False,
    ) -> int:
        unique: dict[str, str] = {}
        for c in chunks:
            cid = hashlib.sha1(f"{source}|{c}".encode("utf-8")).hexdigest()
            unique.setdefault(cid, c)
        if not unique:
            return 0

        ids, texts = list(unique), list(unique.values())
        for i in range(0, len(texts), BATCH_SIZE):
            part_ids = ids[i : i + BATCH_SIZE]
            part_texts = texts[i : i + BATCH_SIZE]
            self._with_retry(
                lambda: self._index_batch(chat_id, part_ids, part_texts, source, group, restricted)
            )
        self._invalidate(chat_id)
        return len(texts)

    def _invalidate(self, chat_id: int) -> None:
        if chat_id == SHARED_CHAT_ID:
            self._cache.clear_all()  # shared data affects every chat's answers
        else:
            self._cache.clear(chat_id)

    def _index_batch(
        self,
        chat_id: int,
        ids: list[str],
        texts: list[str],
        source: str,
        group: str | None = None,
        restricted: bool = False,
    ) -> None:
        embeddings = self._embedder.embed_documents(texts)
        self._kb.upsert(chat_id, ids, texts, embeddings, source, group, restricted)

    def _replace_source(
        self,
        chat_id: int,
        source: str,
        chunks: list[str],
        group: str | None = None,
        restricted: bool = False,
    ) -> None:
        key = group or source
        self._kb.delete_group(chat_id, key) if group else self._kb.delete_source(chat_id, key)
        self._invalidate(chat_id)  # the old answers may cite the deleted data
        if chunks:
            self._add_chunks(chat_id, chunks, source, group, restricted)

    @staticmethod
    def _with_retry(action) -> None:
        for attempt in range(1, MAX_ATTEMPTS + 1):
            try:
                action()
                return
            except Exception:
                if attempt == MAX_ATTEMPTS:
                    raise
                log.warning("indexing failed (attempt %d), retrying after a pause", attempt)
                time.sleep(20 * attempt)
