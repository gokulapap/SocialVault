"""Critical invariant: the RAW layer is append-only.

If any of these tests fail, the RAW immutability promise is broken.
"""
from __future__ import annotations

from datetime import datetime, timezone

import pytest

from socialvault.core.exceptions import RawImmutabilityViolation
from socialvault.core.models import Asset, ContentType, ProviderItem
from socialvault.raw.writer import RawWriter


def _item(payload: dict, *, asset: Asset | None = None) -> ProviderItem:
    return ProviderItem(
        external_id="x1",
        provider="demo",
        user_id="u1",
        content_type=ContentType.TEXT,
        payload=payload,
        asset=asset,
        fetched_at=datetime(2026, 4, 28, 12, 0, tzinfo=timezone.utc),
    )


def test_write_then_dedupe(storage):
    w = RawWriter(storage)
    ref1, created1 = w.write(_item({"body": "hello"}))
    ref2, created2 = w.write(_item({"body": "hello"}))
    assert created1 is True
    assert created2 is False
    assert ref1.raw_id == ref2.raw_id


def test_payload_overwrite_refused(storage):
    w = RawWriter(storage)
    ref, _ = w.write(_item({"body": "hello"}))
    payload_path = ref.path + "/raw.json"
    with pytest.raises(RawImmutabilityViolation):
        storage.put(payload_path, b"tampered", immutable=True)


def test_local_files_chmod_readonly(storage, vault_root):
    w = RawWriter(storage)
    ref, _ = w.write(_item({"body": "hello"}))
    path = vault_root / ref.path / "raw.json"
    mode = path.stat().st_mode & 0o777
    assert mode & 0o222 == 0  # no write bit anywhere


def test_delete_refuses_immutable(storage):
    w = RawWriter(storage)
    ref, _ = w.write(_item({"body": "hello"}))
    payload_path = ref.path + "/raw.json"
    with pytest.raises(RawImmutabilityViolation):
        storage.delete(payload_path)


def test_asset_round_trip(storage):
    w = RawWriter(storage)
    asset = Asset(url="x", filename="a.bin", mime="application/octet-stream", bytes_=b"\x00\x01\x02")
    ref, created = w.write(_item({"body": "with asset"}, asset=asset))
    assert created is True
    assert storage.get(ref.path + "/a.bin") == b"\x00\x01\x02"


def test_index_populated_on_write(storage):
    """Writes must update the centralized item index."""
    from socialvault.raw.index import RawIndex

    w = RawWriter(storage)
    w.write(_item({"body": "indexed"}))
    entries = RawIndex(storage).list("u1")
    assert len(entries) == 1
    assert entries[0].user_id == "u1"
    assert entries[0].provider == "demo"
    assert entries[0].content_type == ContentType.TEXT
