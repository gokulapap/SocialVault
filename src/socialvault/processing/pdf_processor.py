"""PDFProcessor — research papers, slide decks, scanned docs.

Reads the asset bytes from RAW, extracts text + headings via `pypdf`. We
detect "headings" by looking at lines whose font-rendered length is short
and whose surrounding lines are blank — a heuristic that works well enough
for typed PDFs. Scanned PDFs would route through the OCR codepath
(future).
"""
from __future__ import annotations

import io
import re
from typing import Any

from ..core.exceptions import ProcessingError
from ..core.models import ContentType, ProcessingResult, RawRef
from ..core.registry import register_processor
from .base import Processor, ProcessorContext


@register_processor(ContentType.PDF.value)
class PDFProcessor(Processor):
    name = "pdf"
    version = "1.0.0"
    content_types = (ContentType.PDF,)

    async def process(self, ref: RawRef, ctx: ProcessorContext) -> ProcessingResult:
        meta = ctx.reader.read_metadata(ref)
        if not meta.asset_filename:
            raise ProcessingError("PDF has no asset")
        data = ctx.reader.read_asset(ref, meta.asset_filename)
        text, sections, page_count = self._extract(data)
        payload: dict[str, Any] = ctx.reader.read_payload(ref)
        title = (
            payload.get("title")
            or _first_heading(sections)
            or meta.asset_filename
        )
        item = self.base_item(ref, title=title, cleaned_text=text)
        item.source_url = payload.get("url") or payload.get("source_url")
        item.author = payload.get("author")
        item.extra = {"page_count": page_count, "sections": sections[:50]}
        return ProcessingResult(item=item)

    @staticmethod
    def _extract(data: bytes) -> tuple[str, list[str], int]:
        try:
            from pypdf import PdfReader  # type: ignore
        except ImportError as e:  # pragma: no cover
            raise ProcessingError(f"pypdf missing: {e}") from e
        try:
            reader = PdfReader(io.BytesIO(data))
        except Exception as e:  # noqa: BLE001
            raise ProcessingError(f"pdf parse failed: {e}") from e
        chunks: list[str] = []
        for p in reader.pages:
            try:
                chunks.append(p.extract_text() or "")
            except Exception:  # noqa: BLE001 — bad page, skip
                continue
        text = "\n\n".join(chunks).strip()
        sections = _heuristic_sections(text)
        return text, sections, len(reader.pages)


_HEADING = re.compile(r"^(?:[A-Z0-9][A-Z0-9 .\-]{2,80})$")


def _heuristic_sections(text: str) -> list[str]:
    lines = text.splitlines()
    out: list[str] = []
    for i, raw in enumerate(lines):
        s = raw.strip()
        if not s:
            continue
        if _HEADING.match(s) and (i == 0 or not lines[i - 1].strip()):
            out.append(s)
    return out


def _first_heading(sections: list[str]) -> str | None:
    return sections[0] if sections else None
