"""End-to-end pipeline test using the demo provider.

This is the test that proves the architecture: the full ingest → RAW →
process → enrich → dedupe → write path runs cleanly with the in-memory
queue, the local-FS storage, the rule-based LLM client, and the hashing
embedder. No network, no external services, no creds.
"""
from __future__ import annotations

import asyncio

import pytest

from socialvault.dedupe.hash_dedupe import HashDedupe
from socialvault.dedupe.semantic_dedupe import SemanticDedupe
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
from socialvault.processed.index import IndexStore
from socialvault.processing.engine import ProcessingEngine


@pytest.mark.asyncio
async def test_demo_pipeline_end_to_end(storage):
    queue = MemoryQueue()
    engine = ProcessingEngine(
        storage,
        enrichment=RuleBasedClient(),
        embedder=HashingEmbedder(),
        hash_dedupe=HashDedupe(storage),
        semantic_dedupe=SemanticDedupe(storage),
    )
    ing = IngestionWorker(queue, storage)
    proc = ProcessingWorker(queue, engine)

    await ing.kick("demo", "u1")
    await asyncio.wait_for(
        drain_until_idle([ing, proc], queue, qs=[INGEST_QUEUE, PROCESS_QUEUE]),
        timeout=15.0,
    )

    idx = IndexStore(storage)
    records = list(idx.iter_records("u1"))
    # Demo emits 6 items (one of each content type) — all should land.
    assert len(records) == 6
    types = {r["content_type"] for r in records}
    assert types == {"link", "text", "image", "pdf", "video", "document"}
    # Each record must point back into RAW
    for r in records:
        assert r["raw_ref_path"]
        assert r["raw_ref_path"].startswith("vault/u1/raw/")
    # Categorization happened
    assert any(r["category"] != "other" for r in records)
    # Markdown rendered
    for r in records:
        assert storage.exists(r["md_path"])
