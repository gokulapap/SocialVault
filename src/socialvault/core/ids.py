"""Hashing + ID helpers. All RAW dedupe routes through `content_hash`."""
from __future__ import annotations

import hashlib
import re
from datetime import datetime, timezone

from slugify import slugify

try:
    import blake3 as _blake3  # type: ignore
except ImportError:  # pragma: no cover
    _blake3 = None  # type: ignore[assignment]


def content_hash(data: bytes) -> str:
    """Stable hex digest of arbitrary bytes. blake3 if available, else sha256.

    The prefix (`b3:` / `s2:`) is part of the hash so callers can tell which
    algorithm was used without a separate field — and so we can migrate
    cleanly later.
    """
    if _blake3 is not None:
        return "b3:" + _blake3.blake3(data).hexdigest()
    return "s2:" + hashlib.sha256(data).hexdigest()


def deterministic_id(*parts: str) -> str:
    """Hash of joined parts. Used for processed-record IDs so the same input
    always produces the same output (idempotency)."""
    joined = "\x1f".join(parts).encode("utf-8")
    return hashlib.sha256(joined).hexdigest()[:24]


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
    return datetime.now(tz=timezone.utc)
