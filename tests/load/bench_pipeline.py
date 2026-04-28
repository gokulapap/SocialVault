"""Throughput microbench for the ingest/process pipeline.

Spins up an in-memory queue + local storage, fires N synthetic items, and
prints items/sec for ingest, process, and end-to-end. Useful as a
regression guard in CI:

    python -m tests.load.bench_pipeline --n 1000
"""
from __future__ import annotations

import argparse
import asyncio
import time
from datetime import datetime, timezone
from pathlib import Path

from socialvault.core.models import ContentType, ProviderItem
from socialvault.dedupe.hash_dedupe import HashDedupe
from socialvault.enrichment.ai_client import RuleBasedClient
from socialvault.enrichment.embeddings import HashingEmbedder
from socialvault.orchestration.memory_queue import MemoryQueue
from socialvault.orchestration.workers import (
    INGEST_QUEUE,
    PROCESS_QUEUE,
    IngestionWorker,
    ProcessingWorker,
    drain_until_idle,
)
from socialvault.processing.engine import ProcessingEngine
from socialvault.raw.writer import RawWriter
from socialvault.storage.local import LocalStorage


def _items(n: int):
    now = datetime.now(tz=timezone.utc)
    for i in range(n):
        yield ProviderItem(
            external_id=f"b{i}",
            provider="bench",
            user_id="bench",
            content_type=ContentType.TEXT,
            payload={"title": f"item {i}", "body": f"item {i} body — kafka kubernetes"},
            fetched_at=now,
        )


async def run(n: int, root: Path) -> None:
    storage = LocalStorage(root)
    queue = MemoryQueue()
    engine = ProcessingEngine(
        storage,
        enrichment=RuleBasedClient(),
        embedder=HashingEmbedder(),
        hash_dedupe=HashDedupe(storage),
    )
    ing = IngestionWorker(queue, storage)  # noqa: F841 — used implicitly via raw_writer
    proc = ProcessingWorker(queue, engine)

    rw = RawWriter(storage)

    t0 = time.monotonic()
    for it in _items(n):
        ref, _ = rw.write(it)
        await queue.enqueue(
            PROCESS_QUEUE,
            __import__("socialvault.orchestration.queue", fromlist=["Job"]).Job(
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
    t1 = time.monotonic()
    print(f"ingest: {n} items in {t1 - t0:.2f}s ({n / (t1 - t0):.0f} items/s)")

    await drain_until_idle([proc], queue, qs=[INGEST_QUEUE, PROCESS_QUEUE], idle_polls=6)
    t2 = time.monotonic()
    print(f"process: {n} items in {t2 - t1:.2f}s ({n / (t2 - t1):.0f} items/s)")
    print(f"end-to-end: {t2 - t0:.2f}s")


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--n", type=int, default=200)
    p.add_argument("--root", type=Path, default=Path("./.bench"))
    args = p.parse_args()
    asyncio.run(run(args.n, args.root))


if __name__ == "__main__":
    main()
