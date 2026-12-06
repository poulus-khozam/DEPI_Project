"""ChromaDB adapters for the knowledge base and the semantic answer cache."""
from __future__ import annotations

import logging
import uuid

import chromadb

from app.domain.models import CachedAnswer, Hit

log = logging.getLogger("rag-bot")

# Data saved before the `restricted` flag existed: forms were always restricted.
_LEGACY_RESTRICTED_PREFIXES = ("استمارة ", "موقف الأجهزة")


def is_restricted(meta: dict | None) -> bool:
    meta = meta or {}
    if "restricted" in meta:
        return meta["restricted"] == "1"
    return str(meta.get("source", "")).startswith(_LEGACY_RESTRICTED_PREFIXES)

_COSINE = {"hnsw:space": "cosine"}


class _ChromaBase:
    prefix: str

    def __init__(self, client: chromadb.ClientAPI) -> None:
        self._client = client

    def _collection(self, chat_id: int):
        return self._client.get_or_create_collection(
            name=f"{self.prefix}_{abs(chat_id)}", metadata=_COSINE
        )

    def clear(self, chat_id: int) -> None:
        try:
            self._client.delete_collection(f"{self.prefix}_{abs(chat_id)}")
        except Exception as e:
            log.info("clear %s: %s", self.prefix, e)


class ChromaKnowledgeBase(_ChromaBase):
    prefix = "chat"

    def upsert(self, chat_id, ids, texts, embeddings, source, group=None, restricted=False) -> None:
        meta = {"source": source, "group": group or source, "restricted": "1" if restricted else "0"}
        self._collection(chat_id).upsert(
            ids=ids,
            documents=texts,
            embeddings=embeddings,
            metadatas=[meta] * len(texts),
        )

    def search(self, chat_id, vec, k, allow_restricted=True) -> list[Hit]:
        col = self._collection(chat_id)
        # Without access, fetch extra results so that filtering still leaves k.
        n = k if allow_restricted else min(col.count(), max(k * 10, 60))
        if n == 0:
            return []
        r = col.query(
            query_embeddings=[vec],
            n_results=n,
            include=["documents", "distances", "metadatas"],
        )
        docs, dists, metas = r["documents"][0], r["distances"][0], r["metadatas"][0]
        hits = [
            Hit(text=d, distance=s, source=(m or {}).get("source", "؟"), restricted=is_restricted(m))
            for d, s, m in zip(docs, dists, metas)
        ]
        if not allow_restricted:
            hits = [h for h in hits if not h.restricted]
        hits = hits[:k]
        log.info("distances: %s", [round(h.distance, 3) for h in hits])
        return hits

    def count(self, chat_id) -> int:
        return self._collection(chat_id).count()

    def delete_source(self, chat_id, source) -> None:
        try:
            self._collection(chat_id).delete(where={"source": source})
        except Exception as e:
            log.info("delete source %s: %s", source, e)

    def delete_group(self, chat_id, group) -> None:
        col = self._collection(chat_id)
        for where in ({"group": group}, {"source": group}):  # second: data saved before groups
            try:
                col.delete(where=where)
            except Exception as e:
                log.info("delete group %s: %s", group, e)


class ChromaAnswerCache(_ChromaBase):
    prefix = "cache"

    def __init__(self, client: chromadb.ClientAPI) -> None:
        super().__init__(client)
        self._generations: dict[int, int] = {}
        self._global = 0

    def generation(self, chat_id: int) -> tuple[int, int]:
        return (self._global, self._generations.get(chat_id, 0))

    def clear(self, chat_id: int) -> None:
        # Bump first: an answer that started before this point must not be saved after it.
        self._generations[chat_id] = self._generations.get(chat_id, 0) + 1
        super().clear(chat_id)

    def clear_all(self) -> None:
        self._global += 1
        for col in self._client.list_collections():
            name = str(getattr(col, "name", col))
            if name.startswith(f"{self.prefix}_"):
                try:
                    self._client.delete_collection(name)
                except Exception as e:
                    log.info("clear_all %s: %s", name, e)

    def find(self, chat_id, vec, max_distance, allow_restricted=True, key="") -> CachedAnswer | None:
        """`key`: for answers built from live facts; only entries saved with the same key match."""
        col = self._collection(chat_id)
        count = col.count()
        if count == 0:
            return None
        query = dict(
            query_embeddings=[vec],
            n_results=min(count, 1 if allow_restricted else 10),
            include=["metadatas", "distances"],
        )
        if key:
            query["where"] = {"key": key}
        r = col.query(**query)
        for dist, meta in zip(r["distances"][0], r["metadatas"][0]):
            log.info("cache distance: %.3f (threshold=%s)", dist, max_distance)
            if dist > max_distance:
                return None
            # Entries saved before the flag existed may hold restricted data: members only.
            if not allow_restricted and meta.get("restricted") != "0":
                continue
            sources = tuple(s for s in meta.get("sources", "").split("\n") if s)
            return CachedAnswer(answer=meta["answer"], sources=sources)
        return None

    def save(self, chat_id, question, answer, vec, sources, restricted=False, key="") -> None:
        self._collection(chat_id).add(
            ids=[str(uuid.uuid4())],
            embeddings=[vec],
            documents=[question],
            metadatas=[{
                "answer": answer,
                "sources": "\n".join(sources),
                "restricted": "1" if restricted else "0",
                "key": key,
            }],
        )


def create_client(persist_dir: str) -> chromadb.ClientAPI:
    return chromadb.PersistentClient(path=persist_dir)
