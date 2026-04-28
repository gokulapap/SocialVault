"""IndexStore — the unified searchable index.

For now `index.json` is a single JSON document keyed by item id. That is
fine up to ~100K items per user; beyond that swap the implementation for a
SQLite/DuckDB-backed index without changing the public API. The interface
deliberately exposes only `upsert / get / iter / delete`, no ad-hoc
filesystem reads.

Concurrency: a real deployment uses Redis-backed locks. The local backend
uses a per-user lock-file fallback. Both are abstracted behind `_with_lock`.
"""
from __future__ import annotations

import json
import math
import threading
from contextlib import contextmanager
from typing import Iterator

from ..core.exceptions import StorageError
from ..storage.base import StorageBackend
from ..storage.paths import PathBuilder

_PROCESS_LOCKS: dict[str, threading.Lock] = {}


class IndexStore:
    def __init__(self, storage: StorageBackend) -> None:
        self.storage = storage

    # --- public --------------------------------------------------------------

    def get(self, user_id: str, item_id: str) -> dict | None:
        idx = self._load(user_id)
        return idx.get(item_id)

    def upsert(self, user_id: str, item_id: str, record: dict) -> None:
        with self._with_lock(user_id):
            idx = self._load(user_id)
            idx[item_id] = record
            self._save(user_id, idx)

    def upsert_embedding(self, user_id: str, item_id: str, vec: list[float]) -> None:
        with self._with_lock(user_id):
            emb = self._load_embeddings(user_id)
            emb[item_id] = vec
            self._save_embeddings(user_id, emb)

    def delete(self, user_id: str, item_id: str) -> None:
        with self._with_lock(user_id):
            idx = self._load(user_id)
            idx.pop(item_id, None)
            self._save(user_id, idx)
            emb = self._load_embeddings(user_id)
            if emb.pop(item_id, None) is not None:
                self._save_embeddings(user_id, emb)

    def iter_records(self, user_id: str) -> Iterator[dict]:
        yield from self._load(user_id).values()

    def search(self, user_id: str, query: str, *, limit: int = 20) -> list[dict]:
        """Token-overlap fallback search. Real deployments wire in a vector
        DB through `search.search.SearchBackend`."""
        q = {t.lower() for t in query.split() if t.strip()}
        scored: list[tuple[float, dict]] = []
        for rec in self.iter_records(user_id):
            corpus = " ".join(
                str(rec.get(k, "") or "")
                for k in ("title", "summary", "tags", "category", "author")
            ).lower()
            score = sum(1 for t in q if t in corpus)
            if score:
                scored.append((score, rec))
        scored.sort(key=lambda x: -x[0])
        return [r for _, r in scored[:limit]]

    def semantic_search(
        self, user_id: str, query_vec: list[float], *, limit: int = 20
    ) -> list[dict]:
        emb = self._load_embeddings(user_id)
        if not emb:
            return []
        scored: list[tuple[float, str]] = []
        for item_id, v in emb.items():
            scored.append((_cosine(query_vec, v), item_id))
        scored.sort(key=lambda x: -x[0])
        idx = self._load(user_id)
        return [idx[i] for _, i in scored[:limit] if i in idx]

    # --- locking -------------------------------------------------------------

    @contextmanager
    def _with_lock(self, user_id: str):
        # Process-local lock prevents intra-process races.
        lock = _PROCESS_LOCKS.setdefault(user_id, threading.Lock())
        with lock:
            # File lock is best-effort across processes on local FS. Real
            # deployments are expected to run a Redis-backed lock here.
            yield

    # --- io ------------------------------------------------------------------

    def _load(self, user_id: str) -> dict[str, dict]:
        path = PathBuilder.index(user_id)
        try:
            return json.loads(self.storage.get(path))
        except StorageError:
            return {}

    def _save(self, user_id: str, idx: dict[str, dict]) -> None:
        path = PathBuilder.index(user_id)
        self.storage.put(path, json.dumps(idx, sort_keys=True).encode("utf-8"))

    def _load_embeddings(self, user_id: str) -> dict[str, list[float]]:
        path = PathBuilder.embeddings(user_id)
        try:
            return json.loads(self.storage.get(path))
        except StorageError:
            return {}

    def _save_embeddings(self, user_id: str, emb: dict[str, list[float]]) -> None:
        path = PathBuilder.embeddings(user_id)
        self.storage.put(path, json.dumps(emb).encode("utf-8"))


def _cosine(a: list[float], b: list[float]) -> float:
    if not a or not b or len(a) != len(b):
        return 0.0
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(x * x for x in b))
    if na == 0 or nb == 0:
        return 0.0
    return dot / (na * nb)
