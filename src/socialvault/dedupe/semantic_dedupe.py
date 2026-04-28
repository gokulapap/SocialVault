"""Semantic deduplication via cosine similarity on embeddings.

We compare against the existing index. If any record has cosine ≥ threshold,
the new item is rejected. The threshold is conservative by default (0.93)
so true duplicates are caught but related-but-distinct content is kept.
"""
from __future__ import annotations

import json

from ..core.exceptions import DedupeReject, StorageError
from ..core.models import ProcessedItem
from ..storage.base import StorageBackend
from ..storage.paths import PathBuilder


class SemanticDedupe:
    def __init__(self, storage: StorageBackend, *, threshold: float = 0.93) -> None:
        self.storage = storage
        self.threshold = threshold

    def check(self, item: ProcessedItem) -> None:
        if not item.embeddings:
            return
        try:
            emb = json.loads(self.storage.get(PathBuilder.embeddings(item.user_id)))
        except StorageError:
            return
        for other_id, vec in emb.items():
            if other_id == item.id:
                continue
            if _cosine(item.embeddings, vec) >= self.threshold:
                raise DedupeReject(f"semantic dedupe — near-duplicate of {other_id}")


def _cosine(a: list[float], b: list[float]) -> float:
    if not a or not b or len(a) != len(b):
        return 0.0
    import math
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(x * x for x in b))
    if na == 0 or nb == 0:
        return 0.0
    return dot / (na * nb)
