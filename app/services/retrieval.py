"""Searches a chat's own knowledge together with the shared knowledge."""
from __future__ import annotations

from app.domain.interfaces import KnowledgeBase
from app.domain.models import Hit
from app.services.knowledge_service import SHARED_CHAT_ID


def total_count(kb: KnowledgeBase, chat_id: int) -> int:
    n = kb.count(chat_id)
    if chat_id != SHARED_CHAT_ID:
        n += kb.count(SHARED_CHAT_ID)
    return n


def search_scoped(
    kb: KnowledgeBase, chat_id: int, vec: list[float], k: int, allow_restricted: bool = False
) -> list[Hit]:
    scopes = [chat_id] if chat_id == SHARED_CHAT_ID else [chat_id, SHARED_CHAT_ID]
    hits: list[Hit] = []
    for scope in scopes:
        n = min(k, kb.count(scope))
        if n:
            hits.extend(kb.search(scope, vec, n, allow_restricted))
    hits.sort(key=lambda h: h.distance)
    return hits[:k]
