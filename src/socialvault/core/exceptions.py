"""Typed exceptions. Each layer raises its own — never leak provider errors
to the processing layer or storage errors to the API."""
from __future__ import annotations


class SocialVaultError(Exception):
    """Root error for the platform."""


class StorageError(SocialVaultError):
    """Raised by storage backends."""


class RawImmutabilityViolation(StorageError):
    """Attempted to overwrite a path in the RAW layer."""


class ProviderError(SocialVaultError):
    """Raised inside a provider plugin (auth, rate-limit, transport)."""


class ProcessingError(SocialVaultError):
    """Raised inside a processor (parse failure, OCR fail, transcript miss)."""


class DedupeReject(SocialVaultError):
    """Item rejected by dedupe — not an error per se, but flow-control."""


class PluginNotFound(SocialVaultError):
    """No plugin registered under the requested name."""
