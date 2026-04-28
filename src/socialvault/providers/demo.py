"""Demo provider — emits a small set of items so the centralized vault can
be exercised end-to-end with no credentials.

Useful for: smoke-testing ingestion, demoing the MCP server in any
MCP client, integration tests."""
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

# Tiny but valid PNG (1x1 transparent) — enough for asset round-trip testing.
_PNG_BYTES = bytes.fromhex(
    "89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c489"
    "0000000d49444154789c63000100000005000100"
    "0d0a2db40000000049454e44ae426082"
)


@register_provider("demo")
class DemoProvider(SimpleProviderPlugin):
    name = "demo"

    async def authenticate(self) -> AuthContext:
        return AuthContext(provider=self.name)

    async def fetch_items(self, since: Checkpoint) -> AsyncIterator[ProviderItem]:
        now = datetime.now(tz=timezone.utc)
        items: list[ProviderItem] = [
            ProviderItem(
                external_id="demo-link-1",
                provider=self.name,
                user_id=self.user_id,
                content_type=ContentType.LINK,
                title="Pod Security Standards",
                source_url="https://kubernetes.io/docs/concepts/security/pod-security-standards/",
                payload={
                    "url": "https://kubernetes.io/docs/concepts/security/pod-security-standards/",
                    "title": "Pod Security Standards",
                    "summary": (
                        "The Pod Security Standards define three policies — privileged, "
                        "baseline, and restricted — that broadly cover the security spectrum."
                    ),
                },
                fetched_at=now - timedelta(seconds=1),
            ),
            ProviderItem(
                external_id="demo-text-1",
                provider=self.name,
                user_id=self.user_id,
                content_type=ContentType.TEXT,
                title="Notes on durable workers",
                payload={
                    "title": "Notes on durable workers",
                    "body": (
                        "Long-running workers must be idempotent and resumable. Use a "
                        "(user, raw_ref) idempotency key so retries never produce "
                        "duplicate ingested records."
                    ),
                    "author": "gokul",
                },
                fetched_at=now - timedelta(seconds=2),
            ),
            ProviderItem(
                external_id="demo-img-1",
                provider=self.name,
                user_id=self.user_id,
                content_type=ContentType.IMAGE,
                title="demo image",
                payload={"caption": "test image", "tags": ["demo"]},
                asset=Asset(
                    url="https://example.com/img.png",
                    filename="demo.png",
                    mime="image/png",
                    bytes_=_PNG_BYTES,
                ),
                fetched_at=now - timedelta(seconds=3),
            ),
            ProviderItem(
                external_id="demo-vid-1",
                provider=self.name,
                user_id=self.user_id,
                content_type=ContentType.VIDEO,
                title="Introduction to eBPF",
                source_url="https://www.youtube.com/watch?v=dQw4w9WgXcQ",
                payload={
                    "id": "dQw4w9WgXcQ",
                    "title": "Introduction to eBPF",
                    "description": "Fundamentals of eBPF, the verifier, BTF, and tooling.",
                    "duration_s": 720,
                    "channel": "Demo Channel",
                },
                fetched_at=now - timedelta(seconds=4),
            ),
            ProviderItem(
                external_id="demo-doc-1",
                provider=self.name,
                user_id=self.user_id,
                content_type=ContentType.DOCUMENT,
                title="Roadmap Q2",
                payload={
                    "title": "Roadmap Q2",
                    "blocks": [
                        {"type": "heading", "text": "Goals"},
                        {"type": "bullet", "text": "Ship SocialVault v0.2"},
                        {"type": "bullet", "text": "Add provider marketplace"},
                    ],
                    "source": "notion",
                },
                fetched_at=now - timedelta(seconds=5),
            ),
        ]
        for it in items:
            yield it
        _ = since  # demo has no real cursor

    async def checkpoint_sync(self, last_id: str) -> None:  # noqa: D401
        return None
