"""Hashing + ID helpers. All RAW dedupe routes through `content_hash`."""

from __future__ import annotations

import hashlib
import re
from datetime import UTC, datetime

import blake3
from slugify import slugify


def content_hash(data: bytes) -> str:
    """Return the stable BLAKE3 content digest used by RAW ids."""
    return "b3:" + blake3.blake3(data).hexdigest()


def deterministic_id(*parts: str) -> str:
    """Hash of joined parts. Used for processed-record IDs so the same input
    always produces the same output (idempotency)."""
    joined = "\x1f".join(parts).encode("utf-8")
    return hashlib.sha256(joined).hexdigest()[:24]


def item_id(user_id: str, provider: str, content_type: str, raw_id: str) -> str:
    """Stable public id for an indexed RAW record."""
    return deterministic_id(user_id, provider, content_type, raw_id)


_SAFE = re.compile(r"[^a-zA-Z0-9._-]+")


def safe_segment(s: str) -> str:
    """Make a single path segment safe — never empty, never contains '/'."""
    s = _SAFE.sub("-", s).strip("-._") or "_"
    return s[:128]


def slug_for(title: str | None, fallback: str) -> str:
    """Slugify a title for filenames; fall back to a deterministic id."""
    if title:
        s = slugify(title, max_length=80)
        if s:
            return s
    return fallback


def utcnow() -> datetime:
    return datetime.now(tz=UTC)
