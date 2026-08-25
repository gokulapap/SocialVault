"""Redis-backed queue using LIST + a per-job hash for redelivery.

Wire-compatible with `MemoryQueue`. `redis` is an optional dep — import
deferred."""

from __future__ import annotations

import uuid
from typing import Any

from ..core.exceptions import SocialVaultError
from .queue import Job, Queue


class RedisQueue(Queue):
    def __init__(self, url: str = "redis://localhost:6379/0", *, namespace: str = "sv") -> None:
        try:
            import redis.asyncio as redis
        except ImportError as e:  # pragma: no cover
            raise SocialVaultError("Install socialvault[redis] for RedisQueue") from e
        # Typed as Any so Pyright doesn't fight the dynamic async surface.
        self._r: Any = redis.from_url(url, decode_responses=True)
        self.ns = namespace

    def _key(self, q: str) -> str:
        return f"{self.ns}:q:{q}"

    def _inflight(self, q: str) -> str:
        return f"{self.ns}:inflight:{q}"

    async def enqueue(self, q: str, job: Job) -> str:
        if not job.id:
            job.id = uuid.uuid4().hex
        await self._r.rpush(self._key(q), job.to_json())
        return job.id

    async def reserve(self, q: str, *, timeout_s: float = 5.0) -> Job | None:
        # BLMOVE is atomic: pop from the queue and push to inflight. A
        # single long-lived worker recovers abandoned inflight jobs at startup.
        s = await self._r.blmove(self._key(q), self._inflight(q), int(timeout_s) or 1)
        if not s:
            return None
        job = Job.from_json(s)
        job._receipt = s
        job.delivery_count += 1
        return job

    async def ack(self, q: str, job: Job) -> None:
        receipt = job._receipt or job.to_json()
        await self._r.lrem(self._inflight(q), 1, receipt)

    async def nack(self, q: str, job: Job, *, requeue: bool = True) -> None:
        receipt = job._receipt or job.to_json()
        await self._r.lrem(self._inflight(q), 1, receipt)
        if requeue:
            job._receipt = ""
            await self._r.rpush(self._key(q), job.to_json())

    async def size(self, q: str) -> int:
        return int(await self._r.llen(self._key(q)))

    async def recover_inflight(self, q: str) -> int:
        """Return abandoned jobs to the queue before a single worker starts.

        This must only run when no other worker is active. The provided
        deployment intentionally has one writer, so startup recovery is safe.
        """
        recovered = 0
        while await self._r.lmove(self._inflight(q), self._key(q), "LEFT", "RIGHT"):
            recovered += 1
        return recovered
