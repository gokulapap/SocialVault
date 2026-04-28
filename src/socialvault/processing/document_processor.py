"""DocumentProcessor — Notion pages, structured-block documents.

Walks the block tree and renders it back as markdown so the cleaned_text
column is human-readable. Block types we don't recognise are appended
verbatim under a `(unknown block)` marker — never silently dropped.
"""
from __future__ import annotations

from typing import Any

from ..core.models import ContentType, ProcessingResult, RawRef
from ..core.registry import register_processor
from .base import Processor, ProcessorContext


@register_processor(ContentType.DOCUMENT.value)
class DocumentProcessor(Processor):
    name = "document"
    version = "1.0.0"
    content_types = (ContentType.DOCUMENT,)

    async def process(self, ref: RawRef, ctx: ProcessorContext) -> ProcessingResult:
        payload: dict[str, Any] = ctx.reader.read_payload(ref)
        title = payload.get("title") or "(untitled document)"
        blocks = payload.get("blocks") or []
        body = self._render(blocks)
        item = self.base_item(ref, title=title, cleaned_text=body)
        item.source_url = payload.get("url") or payload.get("source")
        item.author = payload.get("author")
        item.extra = {"block_count": len(blocks), "source": payload.get("source")}
        return ProcessingResult(item=item)

    @staticmethod
    def _render(blocks: list[dict]) -> str:
        out: list[str] = []
        for b in blocks:
            t = b.get("type")
            text = (b.get("text") or "").rstrip()
            if not text and t not in {"divider", "image"}:
                continue
            if t == "heading":
                out.append(f"# {text}")
            elif t == "subheading":
                out.append(f"## {text}")
            elif t == "bullet":
                out.append(f"- {text}")
            elif t == "numbered":
                out.append(f"1. {text}")
            elif t == "quote":
                out.append(f"> {text}")
            elif t == "code":
                lang = b.get("language") or ""
                out.append(f"```{lang}\n{text}\n```")
            elif t == "divider":
                out.append("---")
            elif t == "image":
                src = b.get("src") or ""
                out.append(f"![image]({src})")
            else:
                out.append(f"(unknown block: {t})\n{text}")
        return "\n\n".join(out).strip()
