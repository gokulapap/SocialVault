"""Twitter/X bookmarks provider.

Real implementation calls the v2 `/2/users/:id/bookmarks` endpoint with the
user's bearer token. Network calls are guarded so the provider is import-
safe even without `TWITTER_BEARER_TOKEN` set.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import AsyncIterator

import httpx

from ..config import get_settings
from ..core.exceptions import ProviderError
from ..core.models import (
    AuthContext,
    Checkpoint,
    ContentType,
    ProviderItem,
)
from ..core.registry import register_provider
from .base import SimpleProviderPlugin


@register_provider("twitter")
class TwitterBookmarksProvider(SimpleProviderPlugin):
    name = "twitter"
    _BASE = "https://api.twitter.com/2"

    async def authenticate(self) -> AuthContext:
        token = get_settings().twitter_bearer_token
        if not token:
            raise ProviderError("TWITTER_BEARER_TOKEN is not set")
        return AuthContext(provider=self.name, expires_at=None)

    async def fetch_items(self, since: Checkpoint) -> AsyncIterator[ProviderItem]:
        token = get_settings().twitter_bearer_token
        if not token:
            raise ProviderError("TWITTER_BEARER_TOKEN is not set")
        headers = {"Authorization": f"Bearer {token}"}
        params = {
            "max_results": 100,
            "tweet.fields": "created_at,author_id,attachments,entities,public_metrics,lang",
            "expansions": "author_id,attachments.media_keys",
            "media.fields": "url,preview_image_url,type",
            "user.fields": "username,name",
        }
        if since.cursor:
            params["pagination_token"] = since.cursor

        # Twitter requires the user id of the *authenticated* account; we
        # fetch /2/users/me to resolve it.
        async with httpx.AsyncClient(timeout=30.0, headers=headers) as cx:
            me = (await cx.get(f"{self._BASE}/users/me")).json()
            user_id = me.get("data", {}).get("id")
            if not user_id:
                raise ProviderError("could not resolve authenticated user id")

            url = f"{self._BASE}/users/{user_id}/bookmarks"
            while True:
                resp = await cx.get(url, params=params)
                if resp.status_code != 200:
                    raise ProviderError(f"twitter {resp.status_code}: {resp.text[:200]}")
                body = resp.json()
                for tweet in body.get("data", []) or []:
                    yield ProviderItem(
                        external_id=str(tweet["id"]),
                        provider=self.name,
                        user_id=self.user_id,
                        content_type=ContentType.TEXT,
                        payload=tweet,
                        fetched_at=_parse_iso(tweet.get("created_at")) or datetime.now(tz=timezone.utc),
                    )
                next_token = body.get("meta", {}).get("next_token")
                if not next_token:
                    return
                params["pagination_token"] = next_token

    async def checkpoint_sync(self, last_id: str) -> None:  # noqa: D401
        # Persisted by the worker via CheckpointStore. Nothing else to do.
        return None


def _parse_iso(s: str | None) -> datetime | None:
    if not s:
        return None
    try:
        return datetime.fromisoformat(s.replace("Z", "+00:00"))
    except ValueError:
        return None
