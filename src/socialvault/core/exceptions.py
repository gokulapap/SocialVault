"""Typed exceptions. Each layer raises its own — never leak provider errors
to the storage layer or vice versa."""

from __future__ import annotations


class SocialVaultError(Exception):
    """Root error for the platform."""


class StorageError(SocialVaultError):
    """Raised by storage backends."""


class RawImmutabilityViolation(StorageError):
    """Attempted to overwrite a path in the RAW layer."""


class AssetTooLarge(SocialVaultError):
    """An attachment exceeded the configured immutable-vault size limit."""


class IndexCorruptionError(StorageError):
    """An index file exists but is not valid JSON of the expected shape."""


class ProviderError(SocialVaultError):
    """Raised inside a provider plugin (auth, rate-limit, transport)."""


class PluginNotFound(SocialVaultError):
    """No plugin registered under the requested name."""
