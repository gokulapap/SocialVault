"""Demo provider — synthesises a small set of items so the pipeline can be
exercised end-to-end with no credentials.

Emits one of each content type so every processor exercises its happy path.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import AsyncIterator

from ..core.models import (
    Asset,
    AuthContext,
    Checkpoint,
    ContentType,
    ProviderItem,
)
from ..core.registry import register_provider
from .base import SimpleProviderPlugin

# Tiny PNG magic header — enough to be sniffed as image/png without a real PNG.
_PNG_BYTES = (
    b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR"
    b"\x00\x00\x00\x10\x00\x00\x00\x10"
    b"\x08\x06\x00\x00\x00\x1f\xf3\xff\x61"
    b"\x00\x00\x00\x00IEND\xaeB`\x82"
)
# Minimal one-page PDF. Generated via pypdf so the byte layout (xref,
# trailer, startxref) is guaranteed valid and `pypdf.PdfReader` can read
# it back. We do this at module load — the cost is one tiny in-memory
# write at import time.
def _make_demo_pdf() -> bytes:
    import io as _io

    from pypdf import PdfWriter

    w = PdfWriter()
    w.add_blank_page(width=200, height=200)
    buf = _io.BytesIO()
    w.write(buf)
    return buf.getvalue()


_PDF_BYTES = _make_demo_pdf()


@register_provider("demo")
class DemoProvider(SimpleProviderPlugin):
    name = "demo"

    async def authenticate(self) -> AuthContext:
        return AuthContext(provider=self.name)

    async def fetch_items(self, since: Checkpoint) -> AsyncIterator[ProviderItem]:
        now = datetime.now(tz=timezone.utc)
        seq = 0

        async def emit(*, ct: ContentType, ext: str, payload: dict, asset: Asset | None = None):
            nonlocal seq
            seq += 1
            yield ProviderItem(
                external_id=f"demo-{ext}-{seq}",
                provider=self.name,
                user_id=self.user_id,
                content_type=ct,
                payload=payload,
                asset=asset,
                fetched_at=now - timedelta(seconds=seq),
            )

        async for x in emit(
            ct=ContentType.LINK,
            ext="link",
            payload={
                "url": "https://kubernetes.io/docs/concepts/security/pod-security-standards/",
                "title": "Pod Security Standards",
                "html": (
                    "<html><body><article>"
                    "<h1>Pod Security Standards</h1>"
                    "<p>The Pod Security Standards define three different policies "
                    "to broadly cover the security spectrum: privileged, baseline, "
                    "and restricted.</p>"
                    "</article></body></html>"
                ),
            },
        ):
            yield x

        async for x in emit(
            ct=ContentType.TEXT,
            ext="text",
            payload={
                "title": "Notes on durable workers",
                "body": (
                    "Long-running workers must be idempotent and resumable. "
                    "Use a (user, raw_ref, processor_version) idempotency key "
                    "so retries never produce duplicate processed records."
                ),
                "author": "gokul",
            },
        ):
            yield x

        async for x in emit(
            ct=ContentType.IMAGE,
            ext="img",
            payload={"caption": "test image", "ocr_text_hint": "hello world"},
            asset=Asset(url="https://example.com/img.png", filename="demo.png", mime="image/png", bytes_=_PNG_BYTES),
        ):
            yield x

        async for x in emit(
            ct=ContentType.PDF,
            ext="pdf",
            payload={"title": "demo.pdf"},
            asset=Asset(url="https://example.com/demo.pdf", filename="demo.pdf", mime="application/pdf", bytes_=_PDF_BYTES),
        ):
            yield x

        async for x in emit(
            ct=ContentType.VIDEO,
            ext="vid",
            payload={
                "id": "dQw4w9WgXcQ",
                "title": "Introduction to eBPF",
                "transcript": (
                    "Welcome. In this talk we will cover eBPF fundamentals, "
                    "from the verifier to BTF, and how it powers modern "
                    "observability and security tooling on Linux."
                ),
                "duration_s": 720,
            },
        ):
            yield x

        async for x in emit(
            ct=ContentType.DOCUMENT,
            ext="doc",
            payload={
                "title": "Roadmap Q2",
                "blocks": [
                    {"type": "heading", "text": "Goals"},
                    {"type": "bullet", "text": "Ship SocialVault v0.1"},
                    {"type": "bullet", "text": "Add provider marketplace"},
                ],
                "source": "notion",
            },
        ):
            yield x

        # advance checkpoint
        _ = since  # demo has no real cursor

    async def checkpoint_sync(self, last_id: str) -> None:  # noqa: D401
        return None
