"""Contract tests every provider plugin must pass.

Run a registered provider through `authenticate / fetch_items / normalize /
download_assets / checkpoint_sync` and assert the shape of the items.

For network-bound providers (twitter, github_stars, …) the contract test
is gated by env vars — if the credentials aren't there, the test is
skipped, not failed. The DemoProvider runs unconditionally because it has
no external dependencies.
"""
from __future__ import annotations

import os

import pytest

from socialvault.core.models import ContentType, Checkpoint, ProviderItem
from socialvault.core.registry import list_providers


_PROVIDER_ENV: dict[str, list[str]] = {
    "demo": [],
    "twitter": ["TWITTER_BEARER_TOKEN"],
    "github_stars": ["GITHUB_TOKEN"],
    "reddit_saved": ["REDDIT_CLIENT_ID", "REDDIT_CLIENT_SECRET", "REDDIT_REFRESH_TOKEN"],
    "youtube": ["YOUTUBE_API_KEY"],
    "pocket": ["POCKET_CONSUMER_KEY", "POCKET_ACCESS_TOKEN"],
}


@pytest.mark.parametrize("name", sorted(_PROVIDER_ENV))
async def test_provider_emits_valid_items(name):
    plugins = list_providers()
    if name not in plugins:
        pytest.skip(f"{name} not registered")
    needed = _PROVIDER_ENV.get(name, [])
    if needed and not all(os.environ.get(k) for k in needed):
        pytest.skip(f"{name} requires env vars: {needed}")
    cls = plugins[name]
    plugin = cls(user_id="contract-user")
    await plugin.authenticate()

    cp = Checkpoint(user_id="contract-user", provider=name)

    seen = 0
    async for item in plugin.fetch_items(cp):
        assert isinstance(item, ProviderItem)
        assert item.provider == plugin.name == name
        assert item.user_id == "contract-user"
        assert isinstance(item.content_type, ContentType)
        assert isinstance(item.payload, dict) and item.payload
        # normalize must be a function of item alone
        item2 = plugin.normalize_metadata(item)
        assert item2.external_id == item.external_id
        # download_assets returns a ProviderItem (possibly the same one)
        item3 = await plugin.download_assets(item2)
        assert isinstance(item3, ProviderItem)
        seen += 1
        if seen >= 5:
            break

    if name == "demo":
        # demo has 6 hardcoded items
        assert seen == 5  # we break after 5
    await plugin.checkpoint_sync(last_id="x")
