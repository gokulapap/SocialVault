"""Test fixtures shared across the suite.

Tests run fully offline — no network, no API keys, no model downloads.
The demo provider has no external dependencies, so the full ingest →
RAW → MCP path can be exercised on a laptop.
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

os.environ.setdefault("SOCIALVAULT_OFFLINE", "1")
os.environ.setdefault("QUEUE_BACKEND", "memory")
os.environ.setdefault("STORAGE_BACKEND", "local")


@pytest.fixture
def vault_root(tmp_path: Path) -> Path:
    os.environ["VAULT_ROOT"] = str(tmp_path)
    from socialvault.config import get_settings

    get_settings.cache_clear()  # type: ignore[attr-defined]
    return tmp_path


@pytest.fixture
def storage(vault_root: Path):
    from socialvault.storage.local import LocalStorage

    return LocalStorage(vault_root)
