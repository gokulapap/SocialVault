# Provider SDK

A provider is a plugin that *fetches* items from a third-party service. It
does NOT parse, summarize, embed, or categorize — that's the processing
engine's job.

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
        # environment variables directly — settings is the single source.
        return AuthContext(provider=self.name)

    async def fetch_items(self, since: Checkpoint):
        async for story in self._paginate(since.cursor):
            yield ProviderItem(
                external_id=str(story["id"]),
                provider=self.name,
                user_id=self.user_id,
                content_type=ContentType.LINK,
                payload=story,
            )

    def normalize_metadata(self, item: ProviderItem) -> ProviderItem:
        # Optional. Default is passthrough.
        return item

    async def download_assets(self, item: ProviderItem) -> ProviderItem:
        # Optional. Hydrate `item.asset.bytes_` if there's a binary blob.
        return item

    async def checkpoint_sync(self, last_id: str) -> None:
        # CheckpointStore handles persistence — usually no-op here.
        return None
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

  Install the wheel, restart workers, run `socialvault providers list`.

## Hard rules

1. **Never** mutate `item.payload` in place after constructing it. If you
   need to scrub fields, do it inside `normalize_metadata`.
2. **Never** fetch the article body or run readability inside the
   provider — that is the processing engine's job. The provider may
   download a binary blob (PDF, image) that the processor will later
   parse.
3. **Always** populate `external_id`. It is what dedupe and reprocess
   conversations rely on.
4. **Always** raise `ProviderError` on transport / auth issues; do not let
   `httpx.HTTPError` leak, and do not retry inside the provider — that's
   the worker's responsibility.

## Contract test

Every provider gets a free contract test in
`tests/contract/test_provider_contract.py`. If your provider needs
credentials, add them to the `_PROVIDER_ENV` map there; the test will
skip cleanly when those are unset.
