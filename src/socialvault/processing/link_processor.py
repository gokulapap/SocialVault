"""LinkProcessor — articles, blog posts, GitHub README payloads.

Strategy:
  - If the RAW payload has an `html` field, run readability extraction on it.
  - Otherwise, fetch the URL with httpx and extract.
  - If an asset is present (e.g. README markdown from GitHub), use that directly.

Network access is OFF by default during tests (`SOCIALVAULT_OFFLINE=1`), but
the processor still works because the demo + GitHub providers ship the
content inside the RAW payload/asset.
"""
from __future__ import annotations

import os
from typing import Any

import httpx

from ..core.exceptions import ProcessingError
from ..core.models import ContentType, MediaRef, ProcessingResult, RawRef
from ..core.registry import register_processor
from .base import Processor, ProcessorContext


@register_processor(ContentType.LINK.value)
class LinkProcessor(Processor):
    name = "link"
    version = "1.1.0"
    content_types = (ContentType.LINK,)

    async def process(self, ref: RawRef, ctx: ProcessorContext) -> ProcessingResult:
        payload: dict[str, Any] = ctx.reader.read_payload(ref)
        try:
            meta = ctx.reader.read_metadata(ref)
        except Exception as e:  # noqa: BLE001
            raise ProcessingError(f"missing metadata: {e}") from e

        # 1. Markdown README asset? Use it directly.
        if meta.asset_filename and (meta.asset_mime or "").startswith("text/markdown"):
            md = ctx.reader.read_asset(ref, meta.asset_filename).decode("utf-8", errors="ignore")
            title = (
                payload.get("name")
                or payload.get("title")
                or meta.asset_filename
            )
            cleaned = _strip_markdown(md)
            item = self.base_item(ref, title=title, cleaned_text=cleaned)
            item.source_url = payload.get("html_url") or payload.get("url")
            item.author = (payload.get("owner") or {}).get("login") if isinstance(payload.get("owner"), dict) else None
            return ProcessingResult(item=item)

        # 2. Inline HTML payload (provider already grabbed it)?
        html = payload.get("html") or payload.get("content_html")
        url = payload.get("url") or payload.get("html_url") or payload.get("link")

        if html is None and url and not _offline():
            try:
                async with httpx.AsyncClient(
                    follow_redirects=True,
                    timeout=15.0,
                    headers={"User-Agent": "socialvault/0.1 (+https://github.com)"},
                ) as cx:
                    r = await cx.get(url)
                    if r.status_code == 200 and r.headers.get("content-type", "").startswith(("text/html", "application/xhtml")):
                        html = r.text
            except httpx.HTTPError as e:
                raise ProcessingError(f"link fetch failed: {e}") from e

        if not html:
            raise ProcessingError("no html available and offline mode")

        title, cleaned = _readability(html)
        title = payload.get("title") or title or url or "(untitled)"
        item = self.base_item(ref, title=title, cleaned_text=cleaned)
        item.source_url = url
        item.author = payload.get("author") or payload.get("byline")
        item.media_refs = [MediaRef(kind="image", url=img) for img in _images(html)[:6]]
        return ProcessingResult(item=item)


def _offline() -> bool:
    return os.environ.get("SOCIALVAULT_OFFLINE") == "1"


def _readability(html: str) -> tuple[str, str]:
    try:
        from readability import Document  # type: ignore
        from bs4 import BeautifulSoup  # type: ignore
    except ImportError as e:  # pragma: no cover
        raise ProcessingError(f"readability/bs4 missing: {e}") from e
    doc = Document(html)
    title = (doc.short_title() or "").strip()
    summary_html = doc.summary(html_partial=True)
    text = BeautifulSoup(summary_html, "lxml").get_text("\n")
    text = "\n".join(line.strip() for line in text.splitlines() if line.strip())
    return title, text


def _images(html: str) -> list[str]:
    try:
        from bs4 import BeautifulSoup  # type: ignore
    except ImportError:
        return []
    soup = BeautifulSoup(html, "lxml")
    out: list[str] = []
    for img in soup.find_all("img"):
        src = img.get("src") or img.get("data-src")
        if src and src.startswith(("http://", "https://")):
            out.append(src)
    return out


_MD_NOISE = ("<!--", "-->", "<img", "</img>", "[![", "<picture")


def _strip_markdown(md: str) -> str:
    lines = []
    for line in md.splitlines():
        s = line.strip()
        if any(t in s for t in _MD_NOISE):
            continue
        lines.append(line.rstrip())
    return "\n".join(lines).strip()
