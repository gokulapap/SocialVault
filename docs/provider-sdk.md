# Provider SDK

A provider is a plugin that *fetches* items from a third-party service
and writes them as `ProviderItem`s. It does **not** parse, summarize,
embed, or categorize — none of that happens in this version of
SocialVault. The provider's only job is centralized capture.

## The 4-method contract

```python
from socialvault.providers import ProviderPlugin
from socialvault.core.models import (
    AuthContext, Checkpoint, ContentType, ProviderItem,
)
from socialvault.core.registry import register_provider


@register_provider("hackernews_upvotes")
class HackerNewsProvider(ProviderPlugin):
    name = "hackernews_upvotes"

    async def authenticate(self) -> AuthContext:
        # Pull creds from `socialvault.config.get_settings()`. Never read
        # environment variables directly — Settings is the single source.
        return AuthContext(provider=self.name)

    async def fetch_items(self, since: Checkpoint):
        # Fetch newest-first. The cursor is the newest external id committed
        # by the previous successful cycle; it is not an API page token.
        async for story in self._paginate_from_newest():
            external_id = str(story["id"])
            if since.cursor == external_id:
                return
            yield ProviderItem(
                external_id=external_id,
                provider=self.name,
                user_id=self.user_id,
                content_type=ContentType.LINK,
                payload=story,                       # → RAW unmodified
                title=story.get("title"),            # → MCP index
                source_url=story.get("url"),
            )

    def normalize_metadata(self, item: ProviderItem) -> ProviderItem:
        # Optional. Default is passthrough.
        return item

    async def download_assets(self, item: ProviderItem) -> ProviderItem:
        # Optional. Hydrate `item.asset.bytes_` if there is a binary blob.
        return item

```

## Registration

Two ways to register:

* **In-tree**: `@register_provider("name")` (decorator).
* **Out-of-tree (marketplace)**: in your separate package's
  `pyproject.toml`:

  ```toml
  [project.entry-points."socialvault.providers"]
  hackernews_upvotes = "my_pkg.hn:HackerNewsProvider"
  ```

  Install the wheel, restart workers; `socialvault providers list` and
  the MCP `list_providers` tool will show your plugin.

## Hard rules

1. **Never** mutate `item.payload` in place after constructing it. If
   you need to scrub fields, do it inside `normalize_metadata`.
2. **Never** parse or summarize content inside the provider. Hand the
   bytes to RAW and let downstream consumers (the MCP client's LLM)
   reason over them.
3. **Always** populate `external_id` and emit newest-first — the worker uses
   it as the successful-cycle checkpoint. RAW dedupe itself uses payload hash.
4. **Always** raise `ProviderError` on transport / auth issues; do not
   let `httpx.HTTPError` leak, and do not retry inside the provider —
   that is the worker's responsibility.

## What goes into `title` / `source_url`

The MCP server's `list_items` and `search_items` tools surface these
fields. Setting them on `ProviderItem` populates the index without
modifying the RAW payload. If your provider doesn't have a meaningful
title, leave it None — RawWriter falls back to `payload.get("title")`
heuristically.

## Contract test

Every provider is exercised by `tests/contract/test_provider_contract.py`.
If your provider needs credentials, add them to the `_PROVIDER_ENV` map
there; the test will skip cleanly when those are unset.
