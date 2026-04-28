"""Processor contract.

A Processor takes a `RawRef` and returns a `ProcessedItem`. The base class
holds plumbing — version, name, dispatch metadata — and a `process()`
method that subclasses override.

Processors are *pure*: they receive a RawRef and a ProcessorContext (which
gives them read access to RAW + an LLM client) and return a result. They
must not write to storage themselves — that is the engine's job, so writes
are uniform and the engine can attach version metadata, dedupe, archive
etc.
"""
from __future__ import annotations

import abc
from dataclasses import dataclass

from ..core.ids import deterministic_id
from ..core.models import ContentType, ProcessedItem, ProcessingResult, RawRef
from ..raw.reader import RawReader


@dataclass
class ProcessorContext:
    """What a processor sees. Constructed by the engine."""
    reader: RawReader
    user_id: str
    # Pluggable enrichment & embeddings clients are imported lazily because
    # they pull heavy deps (openai, sentence-transformers).
    enrichment: object | None = None
    embedder: object | None = None
    settings: object | None = None


class Processor(abc.ABC):
    """Subclass for each content type."""

    name: str = "abstract"
    version: str = "0.0.0"
    content_types: tuple[ContentType, ...] = ()

    @abc.abstractmethod
    async def process(self, ref: RawRef, ctx: ProcessorContext) -> ProcessingResult:
        """Read RAW via ctx.reader, return a ProcessingResult."""

    # --- helpers for subclasses ---------------------------------------------

    def make_id(self, ref: RawRef) -> str:
        # Deterministic — same RAW → same id. Note: version is intentionally
        # NOT part of the id, so reprocessing replaces the prior processed
        # record (and ProcessedWriter archives the old version's markdown).
        return deterministic_id(
            ref.user_id, ref.provider, ref.content_type.value, ref.raw_id
        )

    def base_item(self, ref: RawRef, *, title: str, cleaned_text: str) -> ProcessedItem:
        from datetime import datetime, timezone
        now = datetime.now(tz=timezone.utc)
        return ProcessedItem(
            id=self.make_id(ref),
            user_id=ref.user_id,
            provider=ref.provider,
            content_type=ref.content_type,
            title=title,
            cleaned_text=cleaned_text,
            ingested_at=now,
            processed_at=now,
            raw_ref_path=ref.path,
            processor_name=self.name,
            processor_version=self.version,
        )
