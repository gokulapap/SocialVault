"""Exact-match deduplication on the cleaned-text hash.

Two distinct provider items can produce the same processed body — e.g. the
same article saved on Pocket and bookmarked on Twitter. Once the bodies
have been normalized, their content_hash collides, and we want to keep
exactly one processed record (with backlinks to all RAW refs).
"""
from __future__ import annotations

import json

from ..core.exceptions import DedupeReject, StorageError
from ..core.ids import content_hash
from ..core.models import ProcessedItem
from ..storage.base import StorageBackend


class HashDedupe:
    def __init__(self, storage: StorageBackend) -> None:
        self.storage = storage

    def _index_path(self, user_id: str) -> str:
        return f"vault/{user_id}/index/dedupe-hash.json"

    def _load(self, user_id: str) -> dict[str, list[str]]:
        try:
            return json.loads(self.storage.get(self._index_path(user_id)))
        except StorageError:
            return {}

    def _save(self, user_id: str, idx: dict[str, list[str]]) -> None:
        self.storage.put(self._index_path(user_id), json.dumps(idx, sort_keys=True).encode("utf-8"))

    def check(self, item: ProcessedItem) -> None:
        """Reject if a *different* raw_ref produces the same cleaned-text
        hash — that's a real cross-source duplicate. Reprocessing the same
        raw_ref (same processed `id`) is fine and must pass through."""
        h = content_hash(item.cleaned_text.encode("utf-8"))
        idx = self._load(item.user_id)
        bucket = idx.get(h, [])
        if bucket and item.raw_ref_path not in bucket:
            bucket.append(item.raw_ref_path)
            idx[h] = bucket
            self._save(item.user_id, idx)
            raise DedupeReject(f"hash dedupe — kept primary {bucket[0]}")
        if not bucket:
            idx[h] = [item.raw_ref_path]
            self._save(item.user_id, idx)
