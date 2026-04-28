"""Plain-text processor — Twitter/X tweets, Reddit comments, raw notes.

Cleans up obvious noise (excess whitespace, tracking params in URLs) and
returns the body verbatim. Heavy lifting (categorization, summary) is
applied by the engine's enrichment step.
"""
from __future__ import annotations

import re

from ..core.models import ContentType, ProcessingResult, RawRef
from ..core.registry import register_processor
from .base import Processor, ProcessorContext

_WS = re.compile(r"[ \t]+")
_NL = re.compile(r"\n{3,}")
_TRACKERS = re.compile(r"[?&](utm_[^=&]+|fbclid|gclid)=[^&]*")


@register_processor(ContentType.TEXT.value)
class TextProcessor(Processor):
    name = "text"
    version = "1.0.0"
    content_types = (ContentType.TEXT,)

    async def process(self, ref: RawRef, ctx: ProcessorContext) -> ProcessingResult:
        payload = ctx.reader.read_payload(ref)
        text = (
            payload.get("body")
            or payload.get("text")
            or payload.get("selftext")
            or payload.get("content")
            or ""
        )
        title = (
            payload.get("title")
            or _first_line(text)
            or "(untitled)"
        )
        cleaned = self._clean(text)
        item = self.base_item(ref, title=title, cleaned_text=cleaned)
        item.author = payload.get("author") or payload.get("username")
        item.source_url = payload.get("url") or payload.get("permalink")
        return ProcessingResult(item=item)

    @staticmethod
    def _clean(s: str) -> str:
        s = _TRACKERS.sub("", s)
        s = _WS.sub(" ", s)
        s = _NL.sub("\n\n", s)
        return s.strip()


def _first_line(s: str) -> str | None:
    for line in (s or "").splitlines():
        line = line.strip()
        if line:
            return line[:120]
    return None
