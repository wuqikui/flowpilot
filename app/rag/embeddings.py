"""Pluggable embedding providers.

- HashingEmbedder: deterministic feature hashing over character n-grams.
  Zero network, zero model download. Used for tests and offline demos.
- OpenAICompatibleEmbedder: any OpenAI-compatible /embeddings endpoint
  (SiliconFlow, DashScope compatible mode, vLLM serving an embedding model...).

Both are async and return plain lists of floats so pgvector can store them.
"""

import hashlib
import math
from typing import Protocol

import httpx

from app.core.config import get_settings
from app.core.logging import get_logger

logger = get_logger(__name__)


class EmbeddingProvider(Protocol):
    dim: int

    async def embed_documents(self, texts: list[str]) -> list[list[float]]: ...

    async def embed_query(self, text: str) -> list[float]: ...


def _ngrams(text: str, sizes: tuple[int, ...] = (2,)) -> list[str]:
    """Character n-grams. Bigram-only: unigrams add noise that inflates cosine
    similarity between unrelated Chinese texts and breaks refusal gating."""
    normalized = text.lower().strip()
    grams: list[str] = []
    for size in sizes:
        if len(normalized) < size:
            grams.append(normalized)
            continue
        grams.extend(normalized[i : i + size] for i in range(len(normalized) - size + 1))
    return grams


class HashingEmbedder:
    """Feature-hashing embedder over character n-grams (deterministic, offline).

    Good enough to make retrieval tests reproducible and to demo the pipeline;
    production quality requires a trained model via the OpenAI provider.
    """

    def __init__(self, dim: int) -> None:
        self.dim = dim

    def _embed(self, text: str) -> list[float]:
        vec = [0.0] * self.dim
        for gram in _ngrams(text):
            digest = hashlib.md5(gram.encode("utf-8")).digest()
            index = int.from_bytes(digest[:4], "little") % self.dim
            sign = 1.0 if digest[4] % 2 == 0 else -1.0
            vec[index] += sign
        norm = math.sqrt(sum(v * v for v in vec)) or 1.0
        return [v / norm for v in vec]

    async def embed_documents(self, texts: list[str]) -> list[list[float]]:
        return [self._embed(t) for t in texts]

    async def embed_query(self, text: str) -> list[float]:
        return self._embed(text)


class OpenAICompatibleEmbedder:
    """Async client for any OpenAI-compatible /embeddings endpoint."""

    def __init__(
        self, api_base: str, api_key: str, model: str, dim: int, timeout: float = 30.0
    ) -> None:
        self.api_base = api_base.rstrip("/")
        self.api_key = api_key
        self.model = model
        self.dim = dim
        self._timeout = timeout

    async def embed_documents(self, texts: list[str]) -> list[list[float]]:
        if not texts:
            return []
        vectors = await self._request(texts)
        if len(vectors) != len(texts):
            raise ValueError(
                f"embedding API returned {len(vectors)} vectors for {len(texts)} inputs"
            )
        return vectors

    async def embed_query(self, text: str) -> list[float]:
        return (await self._request([text]))[0]

    async def _request(self, texts: list[str]) -> list[list[float]]:
        async with httpx.AsyncClient(timeout=self._timeout) as client:
            resp = await client.post(
                f"{self.api_base}/embeddings",
                headers={"Authorization": f"Bearer {self.api_key}"},
                json={"model": self.model, "input": texts},
            )
            resp.raise_for_status()
            payload = resp.json()
        data = sorted(payload["data"], key=lambda item: item["index"])
        vectors = [item["embedding"] for item in data]
        if vectors and len(vectors[0]) != self.dim:
            logger.warning(
                "embedding_dim_mismatch", expected=self.dim, actual=len(vectors[0])
            )
        return vectors


def get_embedder() -> EmbeddingProvider:
    """Factory honoring settings; new providers plug in here."""
    settings = get_settings()
    if settings.embedding_provider == "openai":
        return OpenAICompatibleEmbedder(
            api_base=settings.embedding_api_base,
            api_key=settings.embedding_api_key,
            model=settings.embedding_model,
            dim=settings.embedding_dim,
        )
    return HashingEmbedder(dim=settings.embedding_dim)
