"""Provider plugin contract.

A provider plugin's *only* job is to fetch items from a third-party service
and emit them as `ProviderItem`s. It does not parse, summarize, dedupe,
classify, embed, or store. Those are downstream responsibilities — and
keeping them separate is what allows the same RAW record to be reprocessed
by different processors over time.

Subclass `ProviderPlugin` and implement the four methods. Optionally
register the class with `@register_provider("name")` or by declaring an
entry point in `socialvault.providers`.

Checkpoint semantics are deliberately provider-neutral: ``since.cursor``
is the external id of the newest item committed by the previous successful
cycle. Built-in providers fetch newest-first and stop when they encounter it.
"""

from __future__ import annotations

import abc
from collections.abc import AsyncIterator

from ..core.models import AuthContext, Checkpoint, ProviderItem


class ProviderPlugin(abc.ABC):
    """Abstract base for every provider plugin."""

    name: str = "abstract"

    def __init__(self, user_id: str) -> None:
        self.user_id = user_id

    @abc.abstractmethod
    async def authenticate(self) -> AuthContext:
        """Return an opaque auth context. Reads creds from `Settings`."""

    @abc.abstractmethod
    def fetch_items(self, since: Checkpoint) -> AsyncIterator[ProviderItem]:
        """Async-iterate over items newer than `since`. The plugin is
        responsible for paginating and respecting rate limits.

        Note: this is *not* `async def` — it returns an `AsyncIterator`
        directly so subclasses can use `async def` + `yield`.
        """

    @abc.abstractmethod
    def normalize_metadata(self, item: ProviderItem) -> ProviderItem:
        """Optional: scrub provider-specific fields, drop noise, normalize
        timestamps. Default impl is a passthrough."""
        return item

    @abc.abstractmethod
    async def download_assets(self, item: ProviderItem) -> ProviderItem:
        """Hydrate `item.asset.bytes_` if there is a binary attachment.
        Default impl is a passthrough — text-only providers do nothing."""


# A small convenience base for plugins that don't need normalization or
# asset downloads — most do not.
class SimpleProviderPlugin(ProviderPlugin):
    def normalize_metadata(self, item: ProviderItem) -> ProviderItem:
        return item

    async def download_assets(self, item: ProviderItem) -> ProviderItem:
        return item
