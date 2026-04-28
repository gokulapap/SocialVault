"""End-to-end ingestion via the demo provider.

Proves the architecture: queue → IngestionWorker → RawWriter → RAW + index.
No network, no credentials, no processing — the centralized vault is the
whole product.
"""
from __future__ import annotations

import asyncio

import pytest

from socialvault.orchestration.memory_queue import MemoryQueue
from socialvault.orchestration.workers import (
    INGEST_QUEUE,
    IngestionWorker,
    drain_until_idle,
)
from socialvault.raw.index import RawIndex


@pytest.mark.asyncio
async def test_demo_ingest_end_to_end(storage):
    queue = MemoryQueue()
    worker = IngestionWorker(queue, storage)

    await worker.kick("demo", "u1")
    await asyncio.wait_for(
        drain_until_idle([worker], queue, qs=[INGEST_QUEUE]), timeout=10.0
    )

    entries = RawIndex(storage).list("u1", limit=100)
    # Demo ships 5 items — link, text, image, video, document.
    assert len(entries) == 5
    types = {e.content_type.value for e in entries}
    assert types == {"link", "text", "image", "video", "document"}
    # Image item carries an asset.
    img = next(e for e in entries if e.content_type.value == "image")
    assert img.has_asset is True
    assert img.asset_filename == "demo.png"
    # Idempotency — re-running ingest produces no new items.
    await worker.kick("demo", "u1")
    await asyncio.wait_for(
        drain_until_idle([worker], queue, qs=[INGEST_QUEUE]), timeout=10.0
    )
    again = RawIndex(storage).list("u1", limit=100)
    assert len(again) == 5
