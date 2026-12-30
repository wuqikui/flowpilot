# 余弦相似度决定能否复用答案。更新知识库时递增版本号，阻止旧请求重新写回失效内容。
"""Semantic cache over Redis.

Stores retrieval/answer payloads keyed by query; lookup matches the incoming
query against cached query embeddings (cosine >= threshold) so paraphrases hit
the cache — the classic "语义缓存" from JDs. Uses the pluggable EmbeddingProvider,
so it works offline (hashing) and upgrades automatically with real embeddings.

每个会话单独存放一个 Redis Hash。知识库版本全局共享，旧版本数据逻辑失效后由 TTL 回收。
"""

import hashlib
import json
import time

from app.core.config import get_settings
from app.core.logging import get_logger
from app.db.redis import get_redis
from app.rag.embeddings import get_embedder

logger = get_logger(__name__)

_CACHE_KEY = "flowpilot:scache"
_VERSION = _CACHE_KEY + ":version"


def _cosine(a: list[float], b: list[float]) -> float:
    if not a or not b or len(a) != len(b):
        return 0.0
    dot = sum(x * y for x, y in zip(a, b, strict=True))
    na = sum(x * x for x in a) ** 0.5 or 1.0
    nb = sum(x * x for x in b) ** 0.5 or 1.0
    return dot / (na * nb)


class SemanticCache:
    def __init__(
        self,
        *,
        scope: str | None = None,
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
        self._key = f"{_CACHE_KEY}:session:{scope}" if scope else _CACHE_KEY
        self._version: str | None = None
        self.enabled = settings.semantic_cache_enabled if enabled is None else enabled

    async def get(self, query: str) -> dict | None:
        """Return the cached payload for a semantically-equal query, else None."""
        if not self.enabled:
            return None
        query_vector = await get_embedder().embed_query(query)
        self._version = await get_redis().get(_VERSION) or "0"
        entries = await self._load_all()
        best_key, best_score = None, -1.0
        for entry in entries:
            if entry.get("version") != self._version:
                continue
            score = _cosine(query_vector, entry["embedding"])
            if score > best_score:
                best_key, best_score = entry["key"], score
        if best_key is None or best_score < self.threshold:
            logger.debug("cache_miss", best_score=round(best_score, 3))
            return None
        raw = await get_redis().hget(self._key, best_key)
        if not raw:
            return None
        record = json.loads(raw)
        # 读取候选期间可能发生了知识库更新，再次核对版本后才允许复用。
        if record.get("version") != (await get_redis().get(_VERSION) or "0"):
            return None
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
        client = get_redis()
        version = self._version or await client.get(_VERSION) or "0"
        record = json.dumps(
            {
                "key": key,
                "version": version,
                "embedding": query_vector,
                "payload": payload,
                "ts": time.time(),
            },
            ensure_ascii=False,
        )
        # 必须原子地比较版本并写入；如果分两次调用，删除文档可能恰好发生在两次请求之间。
        stored = await client.eval(
            """
            if (redis.call('GET', KEYS[2]) or '0') ~= ARGV[1] then return 0 end
            redis.call('HSET', KEYS[1], ARGV[2], ARGV[3])
            if tonumber(ARGV[4]) > 0 then redis.call('EXPIRE', KEYS[1], ARGV[4]) end
            return 1
            """,
            2,
            self._key,
            _VERSION,
            version,
            key,
            record,
            self.ttl,
        )
        if not stored:
            return
        await self._trim()
        logger.debug("cache_put", key=key)

    async def invalidate_all(self) -> int:
        """提升全局版本使全部会话失效，返回当前分区物理删除的条数。"""
        client = get_redis()
        async with client.pipeline(transaction=True) as pipe:
            count, _, _ = await pipe.hlen(self._key).incr(_VERSION).delete(self._key).execute()
        self._version = None
        logger.info("cache_invalidated", removed=count)
        return count

    async def _load_all(self, *, include_expired: bool = False) -> list[dict]:
        raw = await get_redis().hgetall(self._key)
        entries: list[dict] = []
        for record in raw.values():
            try:
                entry = json.loads(record)
                if include_expired or self.ttl <= 0 or entry.get("ts", 0) + self.ttl > time.time():
                    entries.append(entry)
            except json.JSONDecodeError:
                continue
        return entries

    async def _trim(self) -> None:
        client = get_redis()
        length = await client.hlen(self._key)
        if length <= self.max_entries:
            return
        entries = await self._load_all(include_expired=True)
        entries.sort(key=lambda e: e.get("ts", 0))
        drop_keys = [e["key"] for e in entries[: length - self.max_entries] if "key" in e]
        if drop_keys:
            await client.hdel(self._key, *drop_keys)


def get_semantic_cache(
    *, user_id: str | None = None, session_id: int | None = None
) -> SemanticCache:
    # 无参数入口供知识库更新全局版本。业务请求必须同时指定用户和会话。
    if user_id is None and session_id is None:
        return SemanticCache()
    if not user_id or session_id is None:
        raise ValueError("缺少用户或会话编号")
    identity = json.dumps([user_id, session_id]).encode()
    return SemanticCache(scope=hashlib.sha256(identity).hexdigest())
