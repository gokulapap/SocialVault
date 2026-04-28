"""Centralized configuration. All env reads go through `Settings`."""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env", env_file_encoding="utf-8", extra="ignore"
    )

    # Storage ----------------------------------------------------------------
    vault_root: Path = Field(default=Path("./.vault"))
    storage_backend: Literal["local", "s3"] = "local"
    s3_bucket: str | None = None
    s3_endpoint: str | None = None
    s3_region: str = "us-east-1"

    # Queue ------------------------------------------------------------------
    queue_backend: Literal["memory", "redis"] = "memory"
    redis_url: str = "redis://localhost:6379/0"

    # Enrichment -------------------------------------------------------------
    llm_backend: Literal["rule_based", "openai"] = "rule_based"
    openai_api_key: str | None = None
    llm_model: str = "gpt-4o-mini"
    embeddings_backend: Literal["hashing", "sentence_transformers", "openai"] = "hashing"
    embeddings_model: str = "text-embedding-3-small"

    # Provider credentials ---------------------------------------------------
    github_token: str | None = None
    twitter_bearer_token: str | None = None
    reddit_client_id: str | None = None
    reddit_client_secret: str | None = None
    reddit_refresh_token: str | None = None
    youtube_api_key: str | None = None
    pocket_consumer_key: str | None = None
    pocket_access_token: str | None = None

    # Processing -------------------------------------------------------------
    processing_max_bytes: int = 100 * 1024 * 1024
    processing_ocr_lang: str = "eng"
    log_level: str = "INFO"


@lru_cache
def get_settings() -> Settings:
    return Settings()
