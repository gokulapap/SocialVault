"""Embedding clients.

Three implementations:

  * `HashingEmbedder` — feature-hashing into a 256-dim vector. No external
    deps. Useful for tests and as a baseline; semantic dedupe still works
    surprisingly well on long-form text with this.
  * `SentenceTransformersEmbedder` — local model, no network.
  * `OpenAIEmbedder` — OpenAI text-embedding-3-small.

Pick via `EMBEDDINGS_BACKEND` in settings.
"""
from __future__ import annotations

import abc
import hashlib
import math
import re

from ..logging import get_logger

log = get_logger(__name__)


class Embedder(abc.ABC):
    dims: int = 0

    @abc.abstractmethod
    async def embed(self, text: str) -> list[float]: ...


# --- hashing baseline ------------------------------------------------------


_TOKEN = re.compile(r"[A-Za-z][A-Za-z0-9-]{1,}")


class HashingEmbedder(Embedder):
    dims = 256

    async def embed(self, text: str) -> list[float]:
        vec = [0.0] * self.dims
        if not text:
            return vec
        tokens = _TOKEN.findall(text.lower())
        if not tokens:
            return vec
        for t in tokens:
            h = int.from_bytes(hashlib.blake2b(t.encode("utf-8"), digest_size=4).digest(), "big")
            idx = h % self.dims
            sign = 1.0 if (h >> 8) & 1 else -1.0
            vec[idx] += sign
        # L2 normalize
        n = math.sqrt(sum(x * x for x in vec)) or 1.0
        return [x / n for x in vec]


# --- sentence-transformers -------------------------------------------------


class SentenceTransformersEmbedder(Embedder):
    def __init__(self, model_name: str = "sentence-transformers/all-MiniLM-L6-v2") -> None:
        try:
            from sentence_transformers import SentenceTransformer  # type: ignore
        except ImportError as e:  # pragma: no cover
            raise ImportError(
                "Install socialvault[embeddings] for SentenceTransformersEmbedder"
            ) from e
        self._m = SentenceTransformer(model_name)
        self.dims = int(self._m.get_sentence_embedding_dimension() or 384)

    async def embed(self, text: str) -> list[float]:
        v = self._m.encode(text or "", normalize_embeddings=True)
        return _to_list(v)


# --- OpenAI ----------------------------------------------------------------


class OpenAIEmbedder(Embedder):
    def __init__(self, api_key: str, model: str = "text-embedding-3-small") -> None:
        self.api_key = api_key
        self.model = model
        self.dims = 1536 if "small" in model else 3072
        self._fallback = HashingEmbedder()

    async def embed(self, text: str) -> list[float]:
        try:
            from openai import AsyncOpenAI  # type: ignore
        except ImportError:
            return await self._fallback.embed(text)
        client = AsyncOpenAI(api_key=self.api_key)
        try:
            r = await client.embeddings.create(model=self.model, input=text or " ")
            return list(r.data[0].embedding)
        except Exception as e:  # noqa: BLE001
            log.warning("openai_embed_failed", err=str(e))
            return await self._fallback.embed(text)


def _to_list(v) -> list[float]:
    try:
        return [float(x) for x in v]
    except TypeError:
        return list(v)


# --- factory ---------------------------------------------------------------


def get_embedder(settings=None) -> Embedder:
    from ..config import get_settings

    s = settings or get_settings()
    if s.embeddings_backend == "openai" and s.openai_api_key:
        return OpenAIEmbedder(s.openai_api_key, model=s.embeddings_model)
    if s.embeddings_backend == "sentence_transformers":
        try:
            return SentenceTransformersEmbedder()
        except ImportError:
            return HashingEmbedder()
    return HashingEmbedder()
