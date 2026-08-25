"""Storage backend interface.

The contract is intentionally tiny — bytes in, bytes out, plus a few atomic
operations RAW depends on (`put_immutable`, `exists`). Anything richer
belongs in the layer above (RawWriter / ProcessedWriter)."""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Iterator


class StorageBackend(ABC):
    """Abstract content-addressable-ish storage.

    Paths are forward-slash separated, relative to the backend's root. The
    backend MUST refuse to put bytes at a path that already exists when
    `immutable=True`.
    """

    @abstractmethod
    def put(self, path: str, data: bytes, *, immutable: bool = False) -> None: ...

    @abstractmethod
    def get(self, path: str) -> bytes: ...

    @abstractmethod
    def exists(self, path: str) -> bool: ...

    @abstractmethod
    def delete(self, path: str) -> None:
        """Used only by the processed layer (re-publishing). Never used on
        RAW paths — see RawWriter for the immutability guard."""

    @abstractmethod
    def list(self, prefix: str) -> Iterator[str]: ...

    @abstractmethod
    def signed_url(self, path: str, *, expires_seconds: int = 300) -> str: ...
