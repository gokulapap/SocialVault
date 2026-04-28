"""Per-processor accuracy tests.

These ride on top of the demo provider so the RAW records are realistic.
Each processor is dispatched via the engine and the output is asserted.
"""
from __future__ import annotations

import asyncio
from datetime import datetime, timezone

import pytest

from socialvault.core.models import (
    Asset,
    ContentType,
    ProviderItem,
)
from socialvault.dedupe.hash_dedupe import HashDedupe
from socialvault.dedupe.semantic_dedupe import SemanticDedupe
from socialvault.enrichment.ai_client import RuleBasedClient
from socialvault.enrichment.embeddings import HashingEmbedder
from socialvault.processing.engine import ProcessingEngine
from socialvault.raw.writer import RawWriter


def _make_engine(storage):
    return ProcessingEngine(
        storage,
        enrichment=RuleBasedClient(),
        embedder=HashingEmbedder(),
        hash_dedupe=HashDedupe(storage),
        semantic_dedupe=SemanticDedupe(storage),
    )


def _ingest(storage, item: ProviderItem):
    ref, _ = RawWriter(storage).write(item)
    return ref


def _now():
    return datetime.now(tz=timezone.utc)


@pytest.mark.asyncio
async def test_text_processor(storage):
    item = ProviderItem(
        external_id="t1",
        provider="demo",
        user_id="u",
        content_type=ContentType.TEXT,
        payload={"title": "Note", "body": "Kubernetes pods are isolated by namespaces."},
        fetched_at=_now(),
    )
    ref = _ingest(storage, item)
    engine = _make_engine(storage)
    res = await engine.process_one(ref)
    assert res.error is None
    assert res.item is not None
    assert res.item.title == "Note"
    assert "kubernetes" in res.item.cleaned_text.lower()
    assert res.item.category.value == "devops"
    assert res.item.embeddings and len(res.item.embeddings) == HashingEmbedder.dims


@pytest.mark.asyncio
async def test_link_processor_with_inline_html(storage):
    item = ProviderItem(
        external_id="l1",
        provider="demo",
        user_id="u",
        content_type=ContentType.LINK,
        payload={
            "url": "https://example.com/post",
            "html": (
                "<html><body><article><h1>OAuth</h1>"
                "<p>OAuth is an open standard for access delegation.</p>"
                "</article></body></html>"
            ),
        },
        fetched_at=_now(),
    )
    ref = _ingest(storage, item)
    engine = _make_engine(storage)
    res = await engine.process_one(ref)
    assert res.error is None and res.item is not None
    assert "OAuth" in res.item.cleaned_text or "oauth" in res.item.cleaned_text.lower()
    assert res.item.source_url == "https://example.com/post"


@pytest.mark.asyncio
async def test_video_processor_uses_inline_transcript(storage):
    item = ProviderItem(
        external_id="v1",
        provider="demo",
        user_id="u",
        content_type=ContentType.VIDEO,
        payload={
            "id": "abc123",
            "title": "Intro to eBPF",
            "transcript": "ebpf is a kernel verifier-checked virtual machine.",
        },
        fetched_at=_now(),
    )
    ref = _ingest(storage, item)
    engine = _make_engine(storage)
    res = await engine.process_one(ref)
    assert res.item is not None
    assert "ebpf" in res.item.cleaned_text.lower()
    assert res.item.source_url == "https://www.youtube.com/watch?v=abc123"
    assert res.item.extra["has_transcript"] is True


@pytest.mark.asyncio
async def test_document_processor_renders_blocks(storage):
    item = ProviderItem(
        external_id="d1",
        provider="demo",
        user_id="u",
        content_type=ContentType.DOCUMENT,
        payload={
            "title": "Specs",
            "blocks": [
                {"type": "heading", "text": "Goals"},
                {"type": "bullet", "text": "Ship v0.1"},
                {"type": "code", "language": "py", "text": "print('hi')"},
            ],
        },
        fetched_at=_now(),
    )
    ref = _ingest(storage, item)
    engine = _make_engine(storage)
    res = await engine.process_one(ref)
    assert res.item is not None
    body = res.item.cleaned_text
    assert "# Goals" in body
    assert "- Ship v0.1" in body
    assert "```py" in body


@pytest.mark.asyncio
async def test_pdf_processor_extracts_some_text(storage):
    # Use the demo provider's known-good tiny PDF.
    from socialvault.providers.demo import _PDF_BYTES

    item = ProviderItem(
        external_id="p1",
        provider="demo",
        user_id="u",
        content_type=ContentType.PDF,
        payload={"title": "demo.pdf"},
        asset=Asset(url="x", filename="demo.pdf", mime="application/pdf", bytes_=_PDF_BYTES),
        fetched_at=_now(),
    )
    ref = _ingest(storage, item)
    engine = _make_engine(storage)
    res = await engine.process_one(ref)
    assert res.item is not None
    assert res.item.title == "demo.pdf"
    assert res.item.extra["page_count"] == 1


@pytest.mark.asyncio
async def test_reprocess_archives_old_version(storage):
    """Calling process_one twice with a bumped processor_version should
    keep the previous markdown in /processed/_archive/."""
    item = ProviderItem(
        external_id="r1",
        provider="demo",
        user_id="u",
        content_type=ContentType.TEXT,
        payload={"title": "Note", "body": "Kafka is a distributed log."},
        fetched_at=_now(),
    )
    ref = _ingest(storage, item)
    engine = _make_engine(storage)
    res1 = await engine.process_one(ref)
    assert res1.item is not None
    md_path = ref_to_md_path(storage, res1.item.id, res1.item.user_id)
    assert md_path is not None and storage.exists(md_path)

    # Bump version; reprocess; old artifact must move under _archive.
    from socialvault.processing.text_processor import TextProcessor
    old_version = TextProcessor.version
    TextProcessor.version = "1.0.1"
    try:
        # bust any cached behavior by re-creating engine/processor
        engine2 = _make_engine(storage)
        res2 = await engine2.process_one(ref)
        assert res2.item is not None
        md_path2 = ref_to_md_path(storage, res2.item.id, res2.item.user_id)
        assert md_path2 is not None
        # New file exists
        assert storage.exists(md_path2)
        # Old file is archived
        archive_paths = [p for p in storage.list("vault/u/processed/_archive/") if p.endswith(".md")]
        assert any("_archive" in p for p in archive_paths)
    finally:
        TextProcessor.version = old_version


def ref_to_md_path(storage, item_id: str, user_id: str) -> str | None:
    from socialvault.processed.index import IndexStore
    rec = IndexStore(storage).get(user_id, item_id)
    return rec["md_path"] if rec else None


_ = asyncio  # keep optional import in scope
