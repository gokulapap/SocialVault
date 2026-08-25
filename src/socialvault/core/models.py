"""Domain models. The shape of these objects is the system's contract.

Two kinds of records flow through SocialVault:

  ProviderItem  — what a provider plugin emits during ingestion.
  RawRecord     — the immutable record stored in the centralized RAW layer.

The RAW layer is the authoritative store. There is no parsed / processed /
knowledge layer — the MCP server reads RAW directly. If higher-level
processing is ever added, it must live downstream of RAW and never mutate it.
"""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from .ids import utcnow

# --- enums -----------------------------------------------------------------


class ContentType(StrEnum):
    PDF = "pdf"
    IMAGE = "image"
    LINK = "link"
    VIDEO = "video"
    TEXT = "text"
    DOCUMENT = "document"


# --- ingestion side --------------------------------------------------------


class Asset(BaseModel):
    """A binary asset attached to a ProviderItem (image, pdf, video file)."""

    url: str
    filename: str | None = None
    mime: str | None = None
    bytes_: bytes | None = Field(default=None, repr=False)


class AuthContext(BaseModel):
    """Returned by ProviderPlugin.authenticate(). Opaque to the rest of the
    system — only the provider that produced it should read it."""

    model_config = ConfigDict(extra="allow")
    provider: str
    expires_at: datetime | None = None


class Checkpoint(BaseModel):
    """Checkpoint state per (user, provider). Persisted by CheckpointStore."""

    user_id: str
    provider: str
    cursor: str | None = None
    last_synced_at: datetime | None = None


class ProviderItem(BaseModel):
    """The unit of work emitted by `ProviderPlugin.fetch_items`.

    Carries the *unprocessed* provider payload. The provider does not parse,
    summarize, or enrich anything — it just ingests.
    """

    external_id: str
    provider: str
    user_id: str
    content_type: ContentType
    payload: dict[str, Any]
    """Original, unmodified provider response. Goes straight to RAW."""
    asset: Asset | None = None
    fetched_at: datetime = Field(default_factory=utcnow)
    title: str | None = None
    """Optional display title; the provider sets it when it knows.
    Used purely for the MCP item index — never modifies the payload."""
    source_url: str | None = None
    """Canonical link to the source content if any."""


# --- RAW layer -------------------------------------------------------------


class RawRef(BaseModel):
    """A pointer into the RAW layer. Stable across re-ingestion."""

    user_id: str
    provider: str
    content_type: ContentType
    raw_id: str
    """Hash-based id; equal to content_hash(raw payload)."""
    path: str
    """Storage-backend-relative path to the record's directory."""


class RawRecord(BaseModel):
    """The actual immutable record stored on disk. Composed of:

      raw.json         — the provider payload (== ProviderItem.payload)
      metadata.json    — this envelope (RawRecord with bytes stripped)
      original_file    — the asset, if any

    The envelope itself never carries the asset bytes — those live next to it.
    """

    ref: RawRef
    external_id: str
    fetched_at: datetime
    payload_hash: str
    asset_hash: str | None = None
    asset_filename: str | None = None
    asset_mime: str | None = None
    asset_bytes: int | None = None
    title: str | None = None
    source_url: str | None = None
    schema_version: int = 1


class IndexEntry(BaseModel):
    """Lightweight per-item record for the centralized item index.

    Held in `vault/{user}/index/items.json`. Built and updated by
    RawWriter at write time so the MCP server can list / search items
    without walking the RAW directory tree.
    """

    item_id: str
    """Stable: hash(user, provider, content_type, raw_id)."""
    user_id: str
    provider: str
    content_type: ContentType
    raw_id: str
    raw_path: str
    external_id: str
    fetched_at: datetime
    title: str | None = None
    source_url: str | None = None
    has_asset: bool = False
    asset_filename: str | None = None
    asset_mime: str | None = None
    asset_bytes: int | None = None
