"""Test fixtures shared across the suite.

Important: these fixtures put SocialVault in fully-offline mode so the
suite runs deterministically — no network, no API keys, no model
downloads. The pipeline still exercises every layer end-to-end thanks to
the demo provider and the rule-based LLM client.
"""
from __future__ import annotations

import os
from pathlib import Path

import pytest

os.environ.setdefault("SOCIALVAULT_OFFLINE", "1")
os.environ.setdefault("LLM_BACKEND", "rule_based")
os.environ.setdefault("EMBEDDINGS_BACKEND", "hashing")
os.environ.setdefault("QUEUE_BACKEND", "memory")
os.environ.setdefault("STORAGE_BACKEND", "local")


@pytest.fixture
def vault_root(tmp_path: Path) -> Path:
    os.environ["VAULT_ROOT"] = str(tmp_path)
    # Force a fresh Settings cache for each test.
    from socialvault.config import get_settings
    get_settings.cache_clear()  # type: ignore[attr-defined]
    return tmp_path


@pytest.fixture
def storage(vault_root: Path):
    from socialvault.storage.local import LocalStorage
    return LocalStorage(vault_root)
