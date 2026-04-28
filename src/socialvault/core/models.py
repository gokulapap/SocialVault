"""Domain models. The shape of these objects is the system's contract.

There are *exactly* three kinds of records that flow through SocialVault:

  ProviderItem  — what a provider plugin emits during ingestion.
  RawRecord     — the immutable record stored in the RAW layer.
  ProcessedItem — the normalized, enriched, searchable record.

Provider plugins must NEVER produce a ProcessedItem. Processors must NEVER
mutate a RawRecord. These boundaries are the heart of the architecture and
are enforced by typing.
"""
from __future__ import annotations

from datetime import datetime
from enum import Enum
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from .ids import utcnow


# --- enums -----------------------------------------------------------------


class ContentType(str, Enum):
    PDF = "pdf"
    IMAGE = "image"
    LINK = "link"
    VIDEO = "video"
    TEXT = "text"
    DOCUMENT = "document"


class Category(str, Enum):
    """Coarse top-level taxonomy. Tags are free-form below this level."""
    AI = "ai"
    SECURITY = "security"
    DEVOPS = "devops"
    DATA = "data"
    PRODUCT = "product"
    ENGINEERING = "engineering"
    DESIGN = "design"
    SCIENCE = "science"
    BUSINESS = "business"
    PERSONAL = "personal"
    OTHER = "other"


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

    Crucially, this object carries the *unprocessed* provider payload. The
    provider has not extracted, summarized, or enriched anything — that's the
    processing engine's job. The decoupling is on purpose.
    """
    external_id: str
    provider: str
    user_id: str
    content_type: ContentType
    payload: dict[str, Any]
    """Original, unmodified provider response. Goes straight to RAW."""
    asset: Asset | None = None
    fetched_at: datetime = Field(default_factory=utcnow)


# --- RAW layer -------------------------------------------------------------


class RawRef(BaseModel):
    """A pointer into the RAW layer. Stable across reprocessing."""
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
    schema_version: int = 1


# --- processing side -------------------------------------------------------


class MediaRef(BaseModel):
    kind: Literal["image", "video", "pdf", "audio", "doc"]
    url: str | None = None
    raw_path: str | None = None
    thumbnail: str | None = None


class ProcessedItem(BaseModel):
    """Unified, normalized schema. This is what the knowledge layer indexes
    and what the API returns."""

    id: str
    """Deterministic — same RawRef + processor_version → same id."""
    user_id: str
    provider: str
    content_type: ContentType

    title: str
    cleaned_text: str
    summary: str | None = None
    source_url: str | None = None
    media_refs: list[MediaRef] = Field(default_factory=list)
    author: str | None = None

    created_at: datetime | None = None
    """When the underlying content was originally created (per provider)."""
    ingested_at: datetime
    """When SocialVault first ingested it."""
    processed_at: datetime
    """When the current processed record was produced."""

    tags: list[str] = Field(default_factory=list)
    category: Category = Category.OTHER
    embeddings: list[float] | None = None

    raw_ref_path: str
    """Pointer back to the RAW record this came from. Required."""
    processor_name: str
    processor_version: str

    extra: dict[str, Any] = Field(default_factory=dict)
    """Processor-specific extras (e.g. PDF page count, video duration)."""


class ProcessingResult(BaseModel):
    """What a Processor returns. Wrapped so the engine can attach errors,
    timing, retries without touching the ProcessedItem."""
    item: ProcessedItem | None = None
    error: str | None = None
    duration_ms: int = 0
    retries: int = 0
