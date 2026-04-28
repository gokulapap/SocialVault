"""ProcessingEngine — the dispatcher.

For each RawRef:
  1. resolve content_type → Processor (registered by entry point or @register)
  2. construct ProcessorContext (reader, enrichment, embedder)
  3. await processor.process(ref, ctx)
  4. apply enrichment (categorize, tag, summarize, embed)
  5. dedupe (hash + semantic)
  6. write via ProcessedWriter
"""
from __future__ import annotations

import time
from typing import TYPE_CHECKING

from ..core.exceptions import DedupeReject, PluginNotFound, ProcessingError
from ..core.models import ProcessedItem, ProcessingResult, RawRef
from ..core.registry import load_processor
from ..logging import get_logger
from ..processed.writer import ProcessedWriter
from ..raw.reader import RawReader
from ..storage.base import StorageBackend
from .base import Processor, ProcessorContext

if TYPE_CHECKING:
    from ..dedupe.hash_dedupe import HashDedupe
    from ..dedupe.semantic_dedupe import SemanticDedupe
    from ..enrichment.ai_client import LLMClient
    from ..enrichment.embeddings import Embedder

log = get_logger(__name__)


class ProcessingEngine:
    def __init__(
        self,
        storage: StorageBackend,
        *,
        enrichment: "LLMClient | None" = None,
        embedder: "Embedder | None" = None,
        hash_dedupe: "HashDedupe | None" = None,
        semantic_dedupe: "SemanticDedupe | None" = None,
    ) -> None:
        self.storage = storage
        self.reader = RawReader(storage)
        self.writer = ProcessedWriter(storage)
        self.enrichment = enrichment
        self.embedder = embedder
        self.hash_dedupe = hash_dedupe
        self.semantic_dedupe = semantic_dedupe

    async def process_one(self, ref: RawRef) -> ProcessingResult:
        t0 = time.monotonic()
        try:
            proc_cls = load_processor(ref.content_type.value)
        except PluginNotFound as e:
            return ProcessingResult(error=str(e))
        proc: Processor = proc_cls()  # type: ignore[call-arg]
        ctx = ProcessorContext(
            reader=self.reader,
            user_id=ref.user_id,
            enrichment=self.enrichment,
            embedder=self.embedder,
        )
        try:
            res = await proc.process(ref, ctx)
        except ProcessingError as e:
            log.warning("processing.error", ref=ref.path, err=str(e))
            return ProcessingResult(error=str(e), duration_ms=int((time.monotonic() - t0) * 1000))
        except Exception as e:  # noqa: BLE001 — bound the blast radius
            log.exception("processing.unexpected", ref=ref.path)
            return ProcessingResult(
                error=f"{type(e).__name__}: {e}",
                duration_ms=int((time.monotonic() - t0) * 1000),
            )

        if res.item is None:
            return res

        item = res.item

        # Enrichment ---------------------------------------------------------
        if self.enrichment is not None:
            try:
                item = await self.enrichment.enrich(item)
            except Exception as e:  # noqa: BLE001
                log.warning("enrichment.error", err=str(e))

        if self.embedder is not None and item.embeddings is None:
            try:
                item.embeddings = await self.embedder.embed(item.cleaned_text)
            except Exception as e:  # noqa: BLE001
                log.warning("embedder.error", err=str(e))

        # Dedupe -------------------------------------------------------------
        try:
            if self.hash_dedupe is not None:
                self.hash_dedupe.check(item)
            if self.semantic_dedupe is not None and item.embeddings:
                self.semantic_dedupe.check(item)
        except DedupeReject as e:
            log.info("dedupe.reject", id=item.id, reason=str(e))
            return ProcessingResult(
                error=f"dedupe: {e}", duration_ms=int((time.monotonic() - t0) * 1000)
            )

        # Persist ------------------------------------------------------------
        self.writer.write(item)
        return ProcessingResult(
            item=item, duration_ms=int((time.monotonic() - t0) * 1000)
        )

    async def reprocess(
        self,
        user_id: str,
        *,
        content_type=None,
        provider: str | None = None,
        since=None,
    ) -> int:
        """Re-run processing on all matching RAW records. Reprocessing
        produces new ProcessedItems with the current processor version; the
        old markdown is archived inside ProcessedWriter."""
        n = 0
        for ref in self.reader.iter_refs(user_id, provider=provider, content_type=content_type):
            if since is not None:
                meta = self.reader.read_metadata(ref)
                if meta.fetched_at < since:
                    continue
            res = await self.process_one(ref)
            if res.item is not None:
                n += 1
        log.info("reprocess.done", user=user_id, count=n)
        return n


# This module is also where the engine wires up the default processors so
# that simply importing the engine ensures all built-in processors are
# registered (even without entry-point loading — e.g. in test environments).
from . import (  # noqa: E402, F401  — registers via @register_processor
    document_processor,
    image_processor,
    link_processor,
    pdf_processor,
    text_processor,
    video_processor,
)


_ = ProcessedItem  # re-export marker for type checkers
