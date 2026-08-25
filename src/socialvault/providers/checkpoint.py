"""Per-(user, provider) checkpoint store. Lives in the index area of the
storage backend so it benefits from the same durability/locking as the
rest of the index."""

from __future__ import annotations

import json

from ..core.exceptions import StorageError
from ..core.ids import utcnow
from ..core.models import Checkpoint
from ..storage.base import StorageBackend
from ..storage.paths import PathBuilder


class CheckpointStore:
    def __init__(self, storage: StorageBackend) -> None:
        self.storage = storage

    def get(self, user_id: str, provider: str) -> Checkpoint:
        try:
            data = json.loads(self.storage.get(PathBuilder.checkpoints(user_id)))
        except StorageError:
            data = {}
        if provider not in data:
            return Checkpoint(user_id=user_id, provider=provider)
        return Checkpoint.model_validate(data[provider])

    def set(self, cp: Checkpoint) -> None:
        path = PathBuilder.checkpoints(cp.user_id)
        try:
            data = json.loads(self.storage.get(path))
        except StorageError:
            data = {}
        cp = cp.model_copy(update={"last_synced_at": utcnow()})
        data[cp.provider] = cp.model_dump(mode="json")
        self.storage.put(path, json.dumps(data, sort_keys=True).encode("utf-8"))
