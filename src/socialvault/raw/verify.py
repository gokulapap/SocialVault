"""Integrity verification for committed immutable RAW records."""

from __future__ import annotations

from typing import TypedDict

from ..core.ids import content_hash
from ..core.models import RawRecord
from ..storage.base import StorageBackend
from ..storage.paths import PathBuilder
from .index import RawIndex


class VerificationFinding(TypedDict):
    path: str
    error: str


class VerificationReport(TypedDict):
    ok: bool
    records: int
    indexed_items: int
    findings: list[VerificationFinding]


def verify_user(storage: StorageBackend, user_id: str) -> VerificationReport:
    """Verify hashes, assets, commit markers, and index references for a user."""
    findings: list[VerificationFinding] = []
    committed_paths: set[str] = set()
    records = 0
    prefix = PathBuilder.raw_prefix(user_id)
    raw_paths = list(storage.list(prefix))

    for path in raw_paths:
        if path.endswith("/raw.json"):
            metadata_path = path[: -len("raw.json")] + "metadata.json"
            if not storage.exists(metadata_path):
                findings.append({"path": path, "error": "commit marker has no metadata"})

    for path in raw_paths:
        if not path.endswith("/metadata.json"):
            continue
        payload_path = path[: -len("metadata.json")] + "raw.json"
        if not storage.exists(payload_path):
            findings.append({"path": path, "error": "metadata has no commit marker"})
            continue
        try:
            record = RawRecord.model_validate_json(storage.get(path))
            _verify_record(storage, record, payload_path, findings)
        except Exception as error:  # an integrity command must report every record
            findings.append({"path": path, "error": str(error)})
            continue
        committed_paths.add(record.ref.path)
        records += 1

    entries = RawIndex(storage).list(user_id, limit=2_147_483_647)
    indexed_paths = {entry.raw_path for entry in entries}
    for entry in entries:
        if entry.raw_path not in committed_paths:
            findings.append(
                {
                    "path": PathBuilder.items_index(user_id),
                    "error": f"index item {entry.item_id} points to an uncommitted record",
                }
            )
    for raw_path in committed_paths - indexed_paths:
        findings.append(
            {
                "path": raw_path,
                "error": "committed record is missing from the item index; run reindex",
            }
        )

    return {
        "ok": not findings,
        "records": records,
        "indexed_items": len(entries),
        "findings": findings,
    }


def _verify_record(
    storage: StorageBackend,
    record: RawRecord,
    payload_path: str,
    findings: list[VerificationFinding],
) -> None:
    payload = storage.get(payload_path)
    if content_hash(payload) != record.payload_hash:
        findings.append({"path": payload_path, "error": "payload hash mismatch"})

    if not record.asset_filename:
        return
    asset_path = f"{record.ref.path}/{record.asset_filename}"
    asset = storage.get(asset_path)
    if record.asset_hash and content_hash(asset) != record.asset_hash:
        findings.append({"path": asset_path, "error": "asset hash mismatch"})
    if record.asset_bytes is not None and len(asset) != record.asset_bytes:
        findings.append({"path": asset_path, "error": "asset byte count mismatch"})


__all__ = ["VerificationReport", "verify_user"]
