"""Factory: pick a storage backend from settings."""

from __future__ import annotations

from ..config import Settings, get_settings
from .base import StorageBackend
from .local import LocalStorage


def get_storage(settings: Settings | None = None) -> StorageBackend:
    s = settings or get_settings()
    if s.storage_backend == "s3":
        from .s3 import S3Storage

        if not s.s3_bucket:
            raise ValueError("S3_BUCKET must be set when STORAGE_BACKEND=s3")
        return S3Storage(s.s3_bucket, endpoint=s.s3_endpoint, region=s.s3_region)
    return LocalStorage(s.vault_root)
