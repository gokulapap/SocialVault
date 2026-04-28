"""In-process queue used by tests and the single-node CLI.

It is *not* durable; do not use this in production. The interface is the
same as RedisQueue so the rest of the system is agnostic."""
from __future__ import annotations

import asyncio
import uuid
from collections import defaultdict, deque
from typing import Deque

from .queue import Job, Queue


class MemoryQueue(Queue):
    def __init__(self) -> None:
        self._qs: dict[str, Deque[Job]] = defaultdict(deque)
        self._inflight: dict[tuple[str, str], Job] = {}
        self._cv = asyncio.Condition()

    async def enqueue(self, q: str, job: Job) -> str:
        async with self._cv:
            if not job.id:
                job.id = uuid.uuid4().hex
            self._qs[q].append(job)
            self._cv.notify_all()
            return job.id

    async def reserve(self, q: str, *, timeout_s: float = 5.0) -> Job | None:
        async with self._cv:
            try:
                await asyncio.wait_for(
                    self._cv.wait_for(lambda: len(self._qs[q]) > 0), timeout=timeout_s
                )
            except asyncio.TimeoutError:
                return None
            job = self._qs[q].popleft()
            job.delivery_count += 1
            self._inflight[(q, job.id)] = job
            return job

    async def ack(self, q: str, job: Job) -> None:
        async with self._cv:
            self._inflight.pop((q, job.id), None)

    async def nack(self, q: str, job: Job, *, requeue: bool = True) -> None:
        async with self._cv:
            self._inflight.pop((q, job.id), None)
            if requeue:
                self._qs[q].append(job)
                self._cv.notify_all()

    async def size(self, q: str) -> int:
        async with self._cv:
            return len(self._qs[q])
