"""RawIndex — a small, queryable view over the centralized RAW store.

Maintained at write time by `RawWriter` so the MCP server (and the CLI)
can list / search / paginate items without walking the RAW directory tree.

The on-disk shape is a single JSON object keyed by `item_id`:

    vault/{user}/index/items.json
        {
          "<item_id>": {  IndexEntry... },
          ...
        }

For ~100K items per user this is fine. Beyond that, swap the implementation
to SQLite/DuckDB without changing the public API. The MCP server only
talks to `RawIndex.search/list/get` — never directly to the JSON file.

Concurrency: a per-user process-local lock prevents intra-process races. The
JSON read-modify-write representation requires one ingestion writer process;
the provided deployment enforces that invariant.
"""

from __future__ import annotations

import builtins
import json
import threading
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from typing import Any, TypedDict, cast

from ..core.exceptions import IndexCorruptionError, StorageError
from ..core.ids import item_id
from ..core.models import ContentType, IndexEntry, RawRecord
from ..storage.base import StorageBackend
from ..storage.paths import PathBuilder

_LOCKS: dict[str, threading.Lock] = {}


class VaultStats(TypedDict):
    total: int
    by_provider: dict[str, int]
    by_content_type: dict[str, int]


class RawIndex:
    def __init__(self, storage: StorageBackend) -> None:
        self.storage = storage

    # --- mutation -----------------------------------------------------------

    def upsert(self, entry: IndexEntry) -> None:
        with self._lock(entry.user_id):
            data = self._load(entry.user_id)
            data[entry.item_id] = entry.model_dump(mode="json")
            self._save(entry.user_id, data)

    def upsert_record(self, record: RawRecord) -> IndexEntry:
        """Project an immutable metadata record into the query index."""
        entry = self.entry_from_record(record)
        self.upsert(entry)
        return entry

    @staticmethod
    def entry_from_record(record: RawRecord) -> IndexEntry:
        ref = record.ref
        return IndexEntry(
            item_id=item_id(
                ref.user_id,
                ref.provider,
                ref.content_type.value,
                ref.raw_id,
            ),
            user_id=ref.user_id,
            provider=ref.provider,
            content_type=ref.content_type,
            raw_id=ref.raw_id,
            raw_path=ref.path,
            external_id=record.external_id,
            fetched_at=record.fetched_at,
            title=record.title,
            source_url=record.source_url,
            has_asset=record.asset_filename is not None,
            asset_filename=record.asset_filename,
            asset_mime=record.asset_mime,
            asset_bytes=record.asset_bytes,
        )

    def rebuild(self, user_id: str) -> int:
        """Recreate a user's query index from committed immutable records."""
        from .reader import RawReader

        rebuilt: dict[str, dict[str, Any]] = {}
        reader = RawReader(self.storage)
        for ref in reader.iter_refs(user_id):
            record = reader.read_metadata(ref)
            entry = self.entry_from_record(record)
            rebuilt[entry.item_id] = entry.model_dump(mode="json")
        with self._lock(user_id):
            self._save(user_id, rebuilt)
        return len(rebuilt)

    def delete(self, user_id: str, item_id: str) -> None:
        with self._lock(user_id):
            data = self._load(user_id)
            if data.pop(item_id, None) is not None:
                self._save(user_id, data)

    # --- read ---------------------------------------------------------------

    def get(self, user_id: str, item_id: str) -> IndexEntry | None:
        data = self._load(user_id)
        d = data.get(item_id)
        return IndexEntry.model_validate(d) if d else None

    def list(
        self,
        user_id: str,
        *,
        provider: str | None = None,
        content_type: ContentType | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> builtins.list[IndexEntry]:
        if limit < 0 or offset < 0:
            raise ValueError("limit and offset must be non-negative")
        items = self._iter(user_id, provider=provider, content_type=content_type)
        # Newest first.
        items_sorted = sorted(items, key=lambda e: e.fetched_at, reverse=True)
        return items_sorted[offset : offset + limit]

    def search(self, user_id: str, query: str, *, limit: int = 20) -> builtins.list[IndexEntry]:
        """Token-overlap match over title + provider + external_id + url.

        We do not parse RAW payloads here — that's outside this version's
        scope. For deeper search, query the MCP server's `get_item` and
        let the client (an LLM) do the heavy lifting."""
        q = {t.lower() for t in query.split() if t.strip()}
        if not q:
            return []
        scored: builtins.list[tuple[int, IndexEntry]] = []
        for entry in self._iter(user_id):
            corpus = " ".join(
                str(x or "")
                for x in (
                    entry.title,
                    entry.provider,
                    entry.content_type.value,
                    entry.external_id,
                    entry.source_url,
                )
            ).lower()
            score = sum(1 for t in q if t in corpus)
            if score:
                scored.append((score, entry))
        scored.sort(key=lambda pair: (pair[0], pair[1].fetched_at), reverse=True)
        return [e for _, e in scored[:limit]]

    def stats(self, user_id: str) -> VaultStats:
        per_provider: dict[str, int] = {}
        per_type: dict[str, int] = {}
        n = 0
        for e in self._iter(user_id):
            per_provider[e.provider] = per_provider.get(e.provider, 0) + 1
            per_type[e.content_type.value] = per_type.get(e.content_type.value, 0) + 1
            n += 1
        return {"total": n, "by_provider": per_provider, "by_content_type": per_type}

    # --- internals ----------------------------------------------------------

    def _iter(
        self,
        user_id: str,
        *,
        provider: str | None = None,
        content_type: ContentType | None = None,
    ) -> Iterable[IndexEntry]:
        for d in self._load(user_id).values():
            try:
                e = IndexEntry.model_validate(d)
            except Exception:
                continue
            if provider and e.provider != provider:
                continue
            if content_type and e.content_type != content_type:
                continue
            yield e

    def _load(self, user_id: str) -> dict[str, dict[str, Any]]:
        path = PathBuilder.items_index(user_id)
        try:
            loaded = json.loads(self.storage.get(path))
        except StorageError:
            return {}
        except (json.JSONDecodeError, UnicodeDecodeError) as e:
            raise IndexCorruptionError(f"invalid item index: {path}") from e
        if not isinstance(loaded, dict):
            raise IndexCorruptionError(f"item index must be a JSON object: {path}")
        return cast(dict[str, dict[str, Any]], loaded)

    def _save(self, user_id: str, data: dict[str, dict[str, Any]]) -> None:
        path = PathBuilder.items_index(user_id)
        self.storage.put(path, json.dumps(data, sort_keys=True).encode("utf-8"))

    @contextmanager
    def _lock(self, user_id: str) -> Iterator[None]:
        lock = _LOCKS.setdefault(user_id, threading.Lock())
        with lock:
            yield
