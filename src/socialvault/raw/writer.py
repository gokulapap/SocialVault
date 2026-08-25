"""RawWriter — the only sanctioned way to write into the RAW layer.

Guarantees:

  1. *Immutability*: every file is written with `immutable=True` so the
     storage backend refuses to overwrite. Local storage atomically links a
     complete read-only file; S3 uses conditional object creation.
  2. *Dedup by content hash*: the directory is keyed on the hash of the
     payload, so re-ingesting the same item is a no-op (the writer detects
     the existing record and returns the existing RawRef).
  3. *Atomicity at the record level*: writes happen in this order —
     asset → metadata → payload → index. Once payload exists the record
     is committed; the index update is best-effort and recoverable
     (rebuildable from the metadata files).
"""

from __future__ import annotations

import json
from datetime import datetime

from ..core.exceptions import AssetTooLarge, RawImmutabilityViolation, StorageError
from ..core.ids import content_hash, item_id, safe_segment
from ..core.models import (
    Asset,
    ContentType,
    ProviderItem,
    RawRecord,
    RawRef,
)
from ..logging import get_logger
from ..storage.base import StorageBackend
from ..storage.paths import PathBuilder
from .index import RawIndex

log = get_logger(__name__)


class RawWriter:
    def __init__(
        self,
        storage: StorageBackend,
        *,
        max_asset_bytes: int = 100 * 1024 * 1024,
    ) -> None:
        if max_asset_bytes <= 0:
            raise ValueError("max_asset_bytes must be positive")
        self.storage = storage
        self.index = RawIndex(storage)
        self.max_asset_bytes = max_asset_bytes

    # --- public API ---------------------------------------------------------

    def write(self, item: ProviderItem) -> tuple[RawRef, bool]:
        """Persist a ProviderItem into the RAW layer.

        Returns (ref, created) — `created` is False if the same content hash
        was already present (idempotent re-ingest).
        """
        payload_bytes = json.dumps(item.payload, sort_keys=True, separators=(",", ":")).encode(
            "utf-8"
        )
        payload_h = content_hash(payload_bytes)
        # The raw_id is derived from the payload hash so the path is stable.
        raw_id = payload_h.split(":", 1)[1][:32]

        existing = self._find_existing(
            item.user_id,
            item.provider,
            item.content_type,
            raw_id,
            payload_h,
        )
        if existing is not None:
            log.debug("raw.dedup_hit", raw_id=raw_id, provider=item.provider)
            self._upsert_record(existing)
            return existing.ref, False

        ref = RawRef(
            user_id=item.user_id,
            provider=item.provider,
            content_type=item.content_type,
            raw_id=raw_id,
            path="",  # filled below
        )
        # `fetched_at` from the item drives the bucket date — keeps a
        # provider-side backfill in the right place rather than today.
        ref.path = PathBuilder.raw_dir(
            item.user_id, item.provider, item.content_type, item.fetched_at, raw_id
        )

        payload_path = PathBuilder.raw_payload(ref, item.fetched_at)
        # 1. Asset (if any).
        asset_hash: str | None = None
        asset_filename: str | None = None
        asset_mime: str | None = None
        asset_bytes_len: int | None = None
        if item.asset is not None:
            asset_hash, asset_filename, asset_mime, asset_bytes_len = self._write_asset(
                ref, item.fetched_at, item.asset
            )

        # 2. Metadata envelope.
        display_title = item.title or item.payload.get("title")
        display_url = item.source_url or (
            item.payload.get("url") or item.payload.get("html_url") or item.payload.get("permalink")
        )
        record = RawRecord(
            ref=ref,
            external_id=item.external_id,
            fetched_at=item.fetched_at,
            payload_hash=payload_h,
            asset_hash=asset_hash,
            asset_filename=asset_filename,
            asset_mime=asset_mime,
            asset_bytes=asset_bytes_len,
            title=display_title,
            source_url=display_url,
        )
        meta_path = PathBuilder.raw_metadata(ref, item.fetched_at)
        try:
            self.storage.put(meta_path, record.model_dump_json().encode("utf-8"), immutable=True)
        except RawImmutabilityViolation:
            existing_record = RawRecord.model_validate_json(self.storage.get(meta_path))
            if existing_record.payload_hash != payload_h:
                raise
            record = existing_record

        # 3. Payload — the *commit marker*.
        try:
            self.storage.put(payload_path, payload_bytes, immutable=True)
        except RawImmutabilityViolation:
            committed = RawRecord.model_validate_json(self.storage.get(meta_path))
            self._upsert_record(committed)
            return committed.ref, False

        # 4. Index. A failure is surfaced so the caller can retry/reindex;
        # the committed RAW record remains intact and recoverable.
        self._upsert_record(record)

        log.info(
            "raw.write",
            user=item.user_id,
            provider=item.provider,
            type=item.content_type.value,
            raw_id=raw_id,
            asset_bytes=asset_bytes_len,
        )
        return ref, True

    # --- internals ----------------------------------------------------------

    def _write_asset(
        self, ref: RawRef, when: datetime, asset: Asset
    ) -> tuple[str, str, str | None, int]:
        if asset.bytes_ is None:
            raise ValueError("RawWriter requires asset.bytes_ to be populated by the provider")
        size = len(asset.bytes_)
        if size > self.max_asset_bytes:
            raise AssetTooLarge(
                f"asset is {size} bytes; configured limit is {self.max_asset_bytes}"
            )
        filename = safe_segment(asset.filename or "asset.bin")
        path = PathBuilder.raw_asset(ref, when, filename)
        h = content_hash(asset.bytes_)
        try:
            self.storage.put(path, asset.bytes_, immutable=True)
        except RawImmutabilityViolation:
            if content_hash(self.storage.get(path)) != h:
                raise
        return h, filename, asset.mime, size

    def _find_existing(
        self,
        user_id: str,
        provider: str,
        content_type: ContentType,
        raw_id: str,
        payload_hash: str,
    ) -> RawRecord | None:
        indexed = self.index.get(
            user_id,
            item_id(user_id, provider, content_type.value, raw_id),
        )
        candidates: list[str] = []
        if indexed is not None:
            candidates.append(f"{indexed.raw_path}/raw.json")
        elif self.storage.exists(PathBuilder.items_index(user_id)):
            # A present index is authoritative for the fast path. We only
            # scan RAW when the index is absent and needs recovery.
            return None
        suffix = f"/{raw_id}/raw.json"
        prefix = PathBuilder.raw_prefix(user_id, provider, content_type)
        candidates.extend(
            path
            for path in self.storage.list(prefix)
            if path.endswith(suffix) and path not in candidates
        )
        for payload_path in candidates:
            if not self.storage.exists(payload_path):
                continue
            meta_path = payload_path[: -len("raw.json")] + "metadata.json"
            try:
                record = RawRecord.model_validate_json(self.storage.get(meta_path))
            except StorageError:
                continue
            if record.payload_hash != payload_hash:
                raise RawImmutabilityViolation(f"raw id collision at {payload_path}")
            return record
        return None

    def _upsert_record(self, record: RawRecord) -> None:
        self.index.upsert_record(record)

    # --- helpers used by read paths -----------------------------------------

    @staticmethod
    def item_id_for(user_id: str, provider: str, content_type: ContentType, raw_id: str) -> str:
        return item_id(user_id, provider, content_type.value, raw_id)


__all__ = ["RawWriter"]
