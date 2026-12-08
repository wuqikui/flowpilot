"""Semantic cache over Redis.

Stores retrieval/answer payloads keyed by query; lookup matches the incoming
query against cached query embeddings (cosine >= threshold) so paraphrases hit
the cache — the classic "语义缓存" from JDs. Uses the pluggable EmbeddingProvider,
so it works offline (hashing) and upgrades automatically with real embeddings.

Index model: one Redis hash ``flowpilot:scache`` mapping query_hash ->
JSON{query, embedding, payload}. Entries are few (max_entries bounded, LRU
trimmed), so a linear scan is fine and keeps Redis dependency-free (no RediSearch).
"""

import hashlib
import json
import time
from dataclasses import dataclass

from app.core.config import get_settings
from app.core.logging import get_logger
from app.db.redis import get_redis
from app.rag.embeddings import get_embedder

logger = get_logger(__name__)

_CACHE_KEY = "flowpilot:scache"


def _cosine(a: list[float], b: list[float]) -> float:
    if not a or not b or len(a) != len(b):
        return 0.0
    dot = sum(x * y for x, y in zip(a, b, strict=True))
    na = sum(x * x for x in a) ** 0.5 or 1.0
    nb = sum(x * x for x in b) ** 0.5 or 1.0
    return dot / (na * nb)


@dataclass
class CachedEntry:
    key: str
    query: str
    payload: dict


class SemanticCache:
    def __init__(
        self,
        *,
        threshold: float | None = None,
        ttl: int | None = None,
        max_entries: int | None = None,
        enabled: bool | None = None,
    ) -> None:
        settings = get_settings()
        self.threshold = settings.semantic_cache_threshold if threshold is None else threshold
        self.ttl = settings.semantic_cache_ttl_seconds if ttl is None else ttl
        self.max_entries = (
            settings.semantic_cache_max_entries if max_entries is None else max_entries
        )
        self.enabled = settings.semantic_cache_enabled if enabled is None else enabled

    async def get(self, query: str) -> dict | None:
        """Return the cached payload for a semantically-equal query, else None."""
        if not self.enabled:
            return None
        query_vector = await get_embedder().embed_query(query)
        entries = await self._load_all()
        best_key, best_score = None, -1.0
        for entry in entries:
            score = _cosine(query_vector, entry["embedding"])
            if score > best_score:
                best_key, best_score = entry["key"], score
        if best_key is None or best_score < self.threshold:
            logger.debug("cache_miss", best_score=round(best_score, 3))
            return None
        record = json.loads(await get_redis().hget(_CACHE_KEY, best_key))
        payload = dict(record.get("payload", {}))
        payload["cache_score"] = round(best_score, 3)
        logger.info("cache_hit", score=round(best_score, 3))
        return payload

    async def put(self, query: str, payload: dict) -> None:
        """Store payload for the query; trims to max_entries (oldest first)."""
        if not self.enabled:
            return
        query_vector = await get_embedder().embed_query(query)
        key = hashlib.sha256(query.encode("utf-8")).hexdigest()[:16]
        record = json.dumps(
            {
                "key": key,
                "query": query,
                "embedding": query_vector,
                "payload": payload,
                "ts": time.time(),
            },
            ensure_ascii=False,
        )
        client = get_redis()
        await client.hset(_CACHE_KEY, key, record)
        if self.ttl > 0:
            await client.expire(_CACHE_KEY, self.ttl)
        await self._trim()
        logger.debug("cache_put", key=key)

    async def invalidate_all(self) -> int:
        """Drop the whole cache (call after KB re-ingestion). Returns removed count."""
        client = get_redis()
        count = await client.hlen(_CACHE_KEY)
        await client.delete(_CACHE_KEY)
        logger.info("cache_invalidated", removed=count)
        return count

    async def _load_all(self) -> list[dict]:
        raw = await get_redis().hgetall(_CACHE_KEY)
        entries: list[dict] = []
        for record in raw.values():
            try:
                entries.append(json.loads(record))
            except json.JSONDecodeError:
                continue
        return entries

    async def _trim(self) -> None:
        client = get_redis()
        length = await client.hlen(_CACHE_KEY)
        if length <= self.max_entries:
            return
        entries = await self._load_all()
        entries.sort(key=lambda e: e.get("ts", 0))
        drop_keys = [e["key"] for e in entries[: length - self.max_entries] if "key" in e]
        if drop_keys:
            await client.hdel(_CACHE_KEY, *drop_keys)


def get_semantic_cache() -> SemanticCache:
    return SemanticCache()
