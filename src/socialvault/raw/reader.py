"""RawReader — read-only access to the centralized RAW layer.

There is intentionally no `update` or `delete` here. RAW is the single
source of truth and never gets mutated after a write commits.
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from typing import Any, cast

from ..core.exceptions import StorageError
from ..core.ids import safe_segment
from ..core.models import ContentType, RawRecord, RawRef
from ..storage.base import StorageBackend
from ..storage.paths import PathBuilder


class RawReader:
    def __init__(self, storage: StorageBackend) -> None:
        self.storage = storage

    # --- single-record reads ------------------------------------------------

    def read_metadata(self, ref: RawRef) -> RawRecord:
        path = ref.path + "/metadata.json"
        return RawRecord.model_validate_json(self.storage.get(path))

    def read_payload(self, ref: RawRef) -> dict[str, Any]:
        path = ref.path + "/raw.json"
        payload = json.loads(self.storage.get(path))
        if not isinstance(payload, dict):
            raise StorageError(f"RAW payload must be a JSON object: {path}")
        return cast(dict[str, Any], payload)

    def read_asset(self, ref: RawRef, filename: str) -> bytes:
        path = ref.path + "/" + safe_segment(filename)
        return self.storage.get(path)

    # --- iteration ----------------------------------------------------------

    def iter_refs(
        self,
        user_id: str,
        provider: str | None = None,
        content_type: ContentType | None = None,
    ) -> Iterator[RawRef]:
        """Yield every committed RawRef under (user, provider?, type?).

        We treat the existence of `raw.json` as the commit marker — see
        RawWriter for why."""
        prefix = PathBuilder.raw_prefix(user_id, provider, content_type)
        for path in self.storage.list(prefix):
            if not path.endswith("/raw.json"):
                continue
            try:
                meta_path = path[: -len("raw.json")] + "metadata.json"
                rec = RawRecord.model_validate_json(self.storage.get(meta_path))
            except StorageError:
                continue
            yield rec.ref
