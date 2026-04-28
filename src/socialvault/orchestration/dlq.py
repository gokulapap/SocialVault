"""Dead-letter queue. Persists permanently-failed jobs as JSONL so they
can be replayed manually or by `socialvault dlq replay`."""
from __future__ import annotations

import json

from ..core.ids import utcnow
from ..logging import get_logger
from ..storage.base import StorageBackend
from ..storage.paths import PathBuilder
from .queue import Job

log = get_logger(__name__)


class DeadLetterQueue:
    def __init__(self, storage: StorageBackend) -> None:
        self.storage = storage

    def park(self, user_id: str, job: Job, *, error: str) -> None:
        path = PathBuilder.dlq(user_id)
        line = json.dumps(
            {
                "ts": utcnow().isoformat(),
                "kind": job.kind,
                "payload": job.payload,
                "deliveries": job.delivery_count,
                "error": error,
            }
        )
        # Append (read-modify-write — fine for a low-volume DLQ; for high
        # volume, redirect to a streaming sink instead).
        try:
            existing = self.storage.get(path).decode("utf-8")
        except Exception:  # noqa: BLE001
            existing = ""
        self.storage.put(path, (existing + line + "\n").encode("utf-8"))
        log.warning("dlq.park", user=user_id, kind=job.kind, error=error[:200])
