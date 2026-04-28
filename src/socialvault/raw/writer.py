"""RawWriter — the only sanctioned way to write into the RAW layer.

Guarantees:

  1. *Immutability*: every file is written with `immutable=True` so the
     storage backend refuses to overwrite. Local backend uses O_EXCL +
     chmod 444; S3 backend uses Object Lock.
  2. *Dedup by content hash*: the directory is keyed on the hash of the
     payload, so re-ingesting the same item is a no-op (the writer detects
     the existing record and returns the existing RawRef).
  3. *Atomicity at the record level*: writes happen in this order —
     metadata → asset → payload. Once payload exists, the record is
     committed. A reader that finds metadata.json without raw.json knows
     the write is in flight and treats the record as not-yet-present.
"""
from __future__ import annotations

import json

from ..core.exceptions import RawImmutabilityViolation
from ..core.ids import content_hash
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

log = get_logger(__name__)


class RawWriter:
    def __init__(self, storage: StorageBackend) -> None:
        self.storage = storage

    # --- public API ---------------------------------------------------------

    def write(self, item: ProviderItem) -> tuple[RawRef, bool]:
        """Persist a ProviderItem into the RAW layer.

        Returns (ref, created) — `created` is False if the same content hash
        was already present (idempotent re-ingest).
        """
        payload_bytes = json.dumps(
            item.payload, sort_keys=True, separators=(",", ":")
        ).encode("utf-8")
        payload_h = content_hash(payload_bytes)
        # The raw_id is derived from the payload hash so the path is stable.
        raw_id = payload_h.split(":", 1)[1][:32]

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
        if self.storage.exists(payload_path):
            log.debug("raw.dedup_hit", raw_id=raw_id, provider=item.provider)
            return ref, False

        # 1. Asset (if any) — atomic enough; metadata records its hash.
        asset_hash: str | None = None
        asset_filename: str | None = None
        asset_mime: str | None = None
        asset_bytes_len: int | None = None
        if item.asset is not None:
            asset_hash, asset_filename, asset_mime, asset_bytes_len = self._write_asset(
                ref, item.fetched_at, item.asset
            )

        # 2. Metadata envelope.
        record = RawRecord(
            ref=ref,
            external_id=item.external_id,
            fetched_at=item.fetched_at,
            payload_hash=payload_h,
            asset_hash=asset_hash,
            asset_filename=asset_filename,
            asset_mime=asset_mime,
            asset_bytes=asset_bytes_len,
        )
        meta_path = PathBuilder.raw_metadata(ref, item.fetched_at)
        try:
            self.storage.put(
                meta_path, record.model_dump_json().encode("utf-8"), immutable=True
            )
        except RawImmutabilityViolation:
            # Concurrent writer beat us — that means raw.json should appear
            # too; treat as already-present.
            return ref, False

        # 3. Payload — the *commit marker*.
        try:
            self.storage.put(payload_path, payload_bytes, immutable=True)
        except RawImmutabilityViolation:
            return ref, False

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
        self, ref: RawRef, when, asset: Asset
    ) -> tuple[str, str, str | None, int]:
        if asset.bytes_ is None:
            raise ValueError(
                "RawWriter requires asset.bytes_ to be populated by the provider"
            )
        filename = asset.filename or "asset.bin"
        path = PathBuilder.raw_asset(ref, when, filename)
        try:
            self.storage.put(path, asset.bytes_, immutable=True)
        except RawImmutabilityViolation:
            # Same hash already there — fine.
            pass
        h = content_hash(asset.bytes_)
        return h, filename, asset.mime, len(asset.bytes_)

    # --- helpers used by reprocess / read paths -----------------------------

    @staticmethod
    def expected_raw_id(payload: dict) -> str:
        b = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
        return content_hash(b).split(":", 1)[1][:32]

    @staticmethod
    def ref_for(
        user_id: str, provider: str, content_type: ContentType, raw_id: str, when
    ) -> RawRef:
        ref = RawRef(
            user_id=user_id,
            provider=provider,
            content_type=content_type,
            raw_id=raw_id,
            path=PathBuilder.raw_dir(user_id, provider, content_type, when, raw_id),
        )
        return ref


__all__ = ["RawWriter"]

