"""IngestionWorker + ProcessingWorker.

The two pools have different scaling profiles (network-bound vs. CPU-
bound), different retry policies, and different rate-limit pressure, so
they run as separate worker classes against different queue lanes.

Both share the same `run_forever` shape and accept `Queue` + `StorageBackend`
abstractions so they're trivial to test with `MemoryQueue + LocalStorage`.
"""
from __future__ import annotations

import asyncio
from typing import Type

from ..core.exceptions import ProviderError
from ..core.models import ContentType, ProviderItem, RawRef
from ..core.registry import load_provider
from ..logging import get_logger
from ..processing.engine import ProcessingEngine
from ..providers.base import ProviderPlugin
from ..providers.checkpoint import CheckpointStore
from ..raw.writer import RawWriter
from ..storage.base import StorageBackend
from .dlq import DeadLetterQueue
from .queue import Job, Queue
from .retry import retry_with_backoff

log = get_logger(__name__)

INGEST_QUEUE = "ingest"
PROCESS_QUEUE = "process"


class IngestionWorker:
    """Drains the `ingest` queue. Each job names a (provider, user_id) pair;
    the worker fetches items, writes them to RAW, and enqueues a `process`
    job with the resulting RawRef."""

    def __init__(
        self,
        queue: Queue,
        storage: StorageBackend,
        *,
        max_attempts: int = 4,
    ) -> None:
        self.queue = queue
        self.storage = storage
        self.raw_writer = RawWriter(storage)
        self.cp_store = CheckpointStore(storage)
        self.dlq = DeadLetterQueue(storage)
        self.max_attempts = max_attempts

    async def run_forever(self, stop: asyncio.Event | None = None) -> None:
        stop = stop or asyncio.Event()
        while not stop.is_set():
            job = await self.queue.reserve(INGEST_QUEUE, timeout_s=0.5)
            if job is None:
                continue
            try:
                await retry_with_backoff(
                    lambda j=job: self._handle(j),
                    max_attempts=self.max_attempts,
                    retry_on=(ProviderError,),
                )
                await self.queue.ack(INGEST_QUEUE, job)
            except Exception as e:  # noqa: BLE001
                self.dlq.park(job.payload.get("user_id", "unknown"), job, error=repr(e))
                await self.queue.nack(INGEST_QUEUE, job, requeue=False)

    async def _handle(self, job: Job) -> None:
        provider_name = job.payload["provider"]
        user_id = job.payload["user_id"]
        cls: Type[ProviderPlugin] = load_provider(provider_name)  # type: ignore[assignment]
        plugin = cls(user_id=user_id)
        await plugin.authenticate()
        cp = self.cp_store.get(user_id, provider_name)
        last_id: str | None = None
        async for item in plugin.fetch_items(cp):
            item = plugin.normalize_metadata(item)
            item = await plugin.download_assets(item)
            ref, created = self.raw_writer.write(item)
            if created:
                await self.queue.enqueue(
                    PROCESS_QUEUE,
                    Job(
                        kind=ref.content_type.value,
                        payload={
                            "user_id": ref.user_id,
                            "provider": ref.provider,
                            "content_type": ref.content_type.value,
                            "raw_id": ref.raw_id,
                            "raw_path": ref.path,
                        },
                    ),
                )
            last_id = item.external_id
        if last_id:
            cp.cursor = last_id
            self.cp_store.set(cp)
        log.info("ingest.cycle_done", provider=provider_name, user=user_id)

    # CLI entrypoint helper --------------------------------------------------

    async def kick(self, provider: str, user_id: str) -> None:
        """Enqueue a single ingestion cycle. Used by `socialvault ingest`."""
        await self.queue.enqueue(
            INGEST_QUEUE, Job(kind=provider, payload={"provider": provider, "user_id": user_id})
        )


class ProcessingWorker:
    """Drains the `process` queue, dispatches via the ProcessingEngine."""

    def __init__(self, queue: Queue, engine: ProcessingEngine, *, max_attempts: int = 3) -> None:
        self.queue = queue
        self.engine = engine
        self.max_attempts = max_attempts
        self.dlq = DeadLetterQueue(engine.storage)

    async def run_forever(self, stop: asyncio.Event | None = None) -> None:
        stop = stop or asyncio.Event()
        while not stop.is_set():
            job = await self.queue.reserve(PROCESS_QUEUE, timeout_s=0.5)
            if job is None:
                continue
            try:
                await retry_with_backoff(
                    lambda j=job: self._handle(j),
                    max_attempts=self.max_attempts,
                )
                await self.queue.ack(PROCESS_QUEUE, job)
            except Exception as e:  # noqa: BLE001
                self.dlq.park(job.payload.get("user_id", "unknown"), job, error=repr(e))
                await self.queue.nack(PROCESS_QUEUE, job, requeue=False)

    async def _handle(self, job: Job) -> None:
        ref = RawRef(
            user_id=job.payload["user_id"],
            provider=job.payload["provider"],
            content_type=ContentType(job.payload["content_type"]),
            raw_id=job.payload["raw_id"],
            path=job.payload["raw_path"],
        )
        res = await self.engine.process_one(ref)
        if res.error and not res.error.startswith("dedupe"):
            raise RuntimeError(res.error)


# --- single-shot helpers used by the CLI -----------------------------------


async def drain_until_idle(
    workers: list,
    queue: Queue,
    *,
    qs: list[str],
    idle_polls: int = 4,
    poll_interval: float = 0.2,
) -> None:
    """Run workers concurrently until every queue is empty for `idle_polls`
    consecutive polls. Used by the CLI when the user just wants to ingest +
    process and exit."""
    stop = asyncio.Event()

    async def watcher() -> None:
        idle = 0
        while not stop.is_set():
            sizes = [await queue.size(q) for q in qs]
            if all(s == 0 for s in sizes):
                idle += 1
                if idle >= idle_polls:
                    stop.set()
                    return
            else:
                idle = 0
            await asyncio.sleep(poll_interval)

    tasks = [asyncio.create_task(w.run_forever(stop)) for w in workers]
    tasks.append(asyncio.create_task(watcher()))
    try:
        await stop.wait()
    finally:
        for t in tasks:
            t.cancel()
        for t in tasks:
            try:
                await t
            except (asyncio.CancelledError, Exception):
                pass


_ = ProviderItem  # re-export marker for type checkers
