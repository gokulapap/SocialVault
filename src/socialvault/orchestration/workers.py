"""IngestionWorker — drains the ingest queue and writes into the RAW layer.

There is no separate processing pool in this version; the centralized RAW
layer + the MCP server is the whole product. If a future version adds a
processing layer it must run downstream of RAW and never block ingestion.
"""

from __future__ import annotations

import asyncio
from contextlib import suppress
from typing import cast

from ..config import get_settings
from ..core.exceptions import ProviderError
from ..core.registry import load_provider
from ..logging import get_logger
from ..providers.base import ProviderPlugin
from ..providers.checkpoint import CheckpointStore
from ..raw.writer import RawWriter
from ..storage.base import StorageBackend
from .dlq import DeadLetterQueue
from .queue import Job, Queue
from .retry import retry_with_backoff

log = get_logger(__name__)

INGEST_QUEUE = "ingest"


class IngestionWorker:
    """Each job names a (provider, user_id) pair; the worker fetches all
    items newer than the saved checkpoint and writes them to RAW."""

    def __init__(
        self,
        queue: Queue,
        storage: StorageBackend,
        *,
        max_attempts: int | None = None,
    ) -> None:
        settings = get_settings()
        self.queue = queue
        self.storage = storage
        self.raw_writer = RawWriter(
            storage,
            max_asset_bytes=settings.ingest_max_asset_bytes,
        )
        self.cp_store = CheckpointStore(storage)
        self.dlq = DeadLetterQueue(storage)
        self.max_attempts = max_attempts or settings.worker_max_attempts
        self.active_jobs = 0
        self.failures: list[tuple[Job, Exception]] = []

    async def run_forever(self, stop: asyncio.Event | None = None) -> None:
        stop = stop or asyncio.Event()
        while not stop.is_set():
            job = await self.queue.reserve(INGEST_QUEUE, timeout_s=0.5)
            if job is None:
                continue
            self.active_jobs += 1
            try:

                async def handle_job(current_job: Job = job) -> None:
                    await self._handle(current_job)

                await retry_with_backoff(
                    handle_job,
                    max_attempts=self.max_attempts,
                    retry_on=(ProviderError,),
                )
                await self.queue.ack(INGEST_QUEUE, job)
            except Exception as e:
                self.dlq.park(job.payload.get("user_id", "unknown"), job, error=repr(e))
                await self.queue.nack(INGEST_QUEUE, job, requeue=False)
                self.failures.append((job, e))
            finally:
                self.active_jobs -= 1

    async def _handle(self, job: Job) -> None:
        provider_name = job.payload["provider"]
        user_id = job.payload["user_id"]
        cls = cast(type[ProviderPlugin], load_provider(provider_name))
        plugin = cls(user_id=user_id)
        await plugin.authenticate()
        cp = self.cp_store.get(user_id, provider_name)
        newest_id: str | None = None
        n_new = 0
        async for item in plugin.fetch_items(cp):
            if item.provider != provider_name or item.user_id != user_id:
                raise ProviderError(
                    "provider emitted an item outside its assigned provider/user namespace"
                )
            if newest_id is None:
                newest_id = item.external_id
            item = plugin.normalize_metadata(item)
            item = await plugin.download_assets(item)
            _, created = self.raw_writer.write(item)
            if created:
                n_new += 1
        if newest_id is not None:
            cp.cursor = newest_id
        # Persist the successful sync time even when there were no new items.
        self.cp_store.set(cp)
        log.info("ingest.cycle_done", provider=provider_name, user=user_id, new_items=n_new)

    # CLI entrypoint helper --------------------------------------------------

    async def kick(self, provider: str, user_id: str) -> None:
        """Enqueue a single ingestion cycle. Used by `socialvault ingest`."""
        await self.queue.enqueue(
            INGEST_QUEUE,
            Job(kind=provider, payload={"provider": provider, "user_id": user_id}),
        )


# --- single-shot helper used by the CLI -----------------------------------


async def drain_until_idle(
    workers: list[IngestionWorker],
    queue: Queue,
    *,
    qs: list[str],
    idle_polls: int = 4,
    poll_interval: float = 0.2,
) -> None:
    """Run workers concurrently until every queue is empty for `idle_polls`
    consecutive polls."""
    stop = asyncio.Event()

    async def watcher() -> None:
        idle = 0
        while not stop.is_set():
            sizes = [await queue.size(q) for q in qs]
            if all(s == 0 for s in sizes) and all(
                getattr(worker, "active_jobs", 0) == 0 for worker in workers
            ):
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
            with suppress(asyncio.CancelledError, Exception):
                await t
