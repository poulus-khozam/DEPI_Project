"""Abstractions (ports). Services depend on these, never on concrete adapters."""
from __future__ import annotations

from typing import Protocol

from app.domain.models import CachedAnswer, ChatTurn, Hit, LLMResult


class Embedder(Protocol):
    def embed_query(self, text: str) -> list[float]: ...

    def embed_documents(self, texts: list[str]) -> list[list[float]]: ...


class KnowledgeBase(Protocol):
    def upsert(
        self,
        chat_id: int,
        ids: list[str],
        texts: list[str],
        embeddings: list[list[float]],
        source: str,
        group: str | None = None,
        restricted: bool = False,
    ) -> None: ...

    def search(
        self, chat_id: int, vec: list[float], k: int, allow_restricted: bool = True
    ) -> list[Hit]: ...

    def count(self, chat_id: int) -> int: ...

    def delete_source(self, chat_id: int, source: str) -> None: ...

    def clear(self, chat_id: int) -> None: ...


class AnswerCache(Protocol):
    def generation(self, chat_id: int) -> object:
        """Changes every time the answers this chat could see are invalidated."""
        ...

    def clear_all(self) -> None:
        """Invalidate every chat's answers (used when shared knowledge changes)."""
        ...

    def find(
        self,
        chat_id: int,
        vec: list[float],
        max_distance: float,
        allow_restricted: bool = True,
        key: str = "",
    ) -> CachedAnswer | None: ...

    def save(
        self,
        chat_id: int,
        question: str,
        answer: str,
        vec: list[float],
        sources: tuple[str, ...],
        restricted: bool = False,
        key: str = "",
    ) -> None: ...

    def clear(self, chat_id: int) -> None: ...


class LLM(Protocol):
    async def complete(self, prompt: str) -> LLMResult: ...


class ToolLLM(Protocol):
    """A model that can ask for tools to be run (function calling)."""

    async def chat(self, messages: list[dict], tools: list[dict]) -> ChatTurn: ...


class DocumentParser(Protocol):
    """Turns raw file bytes into text chunks ready for indexing."""

    extensions: tuple[str, ...]
    unit: str  # label used in replies: "مقطع" or "صف"

    def parse(self, data: bytes) -> list[str]: ...
