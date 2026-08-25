"""Critical invariant: the RAW layer is append-only.

If any of these tests fail, the RAW immutability promise is broken.
"""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from socialvault.core.exceptions import AssetTooLarge, RawImmutabilityViolation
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
        fetched_at=datetime(2026, 4, 28, 12, 0, tzinfo=UTC),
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
    asset = Asset(
        url="x", filename="a.bin", mime="application/octet-stream", bytes_=b"\x00\x01\x02"
    )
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


def test_dedupe_is_stable_across_fetch_dates(storage):
    writer = RawWriter(storage)
    first = _item({"body": "same content"})
    second = first.model_copy(update={"fetched_at": datetime(2026, 5, 1, tzinfo=UTC)})

    first_ref, first_created = writer.write(first)
    second_ref, second_created = writer.write(second)

    assert first_created is True
    assert second_created is False
    assert second_ref.path == first_ref.path
    assert len(list(storage.list("vault/u1/raw"))) == 2  # metadata + payload


def test_asset_filename_is_sanitized_and_round_trips(storage):
    writer = RawWriter(storage)
    asset = Asset(url="x", filename="../unsafe name.bin", bytes_=b"safe")
    ref, _ = writer.write(_item({"body": "asset name"}, asset=asset))

    entry = writer.index.list("u1")[0]
    assert entry.asset_filename == "unsafe-name.bin"
    assert storage.get(f"{ref.path}/{entry.asset_filename}") == b"safe"


def test_asset_size_limit_is_enforced_before_write(storage):
    writer = RawWriter(storage, max_asset_bytes=3)
    asset = Asset(url="x", filename="large.bin", bytes_=b"1234")

    with pytest.raises(AssetTooLarge):
        writer.write(_item({"body": "too large"}, asset=asset))

    assert list(storage.list("vault/u1/raw")) == []


def test_rebuild_restores_deleted_mutable_index(storage):
    from socialvault.raw.index import RawIndex
    from socialvault.storage.paths import PathBuilder

    writer = RawWriter(storage)
    writer.write(_item({"body": "rebuild me"}))
    storage.delete(PathBuilder.items_index("u1"))

    index = RawIndex(storage)
    assert index.list("u1") == []
    assert index.rebuild("u1") == 1
    assert index.list("u1")[0].external_id == "x1"
