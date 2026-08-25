"""Twitter/X bookmarks provider.

Calls the v2 `/2/users/:id/bookmarks` endpoint with an OAuth 2.0 user access
token. An application-only bearer token cannot read private bookmarks.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from datetime import UTC, datetime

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
        params: dict[str, str | int] = {
            "max_results": 100,
            "tweet.fields": "created_at,author_id,attachments,entities,public_metrics,lang",
            "expansions": "author_id,attachments.media_keys",
            "media.fields": "url,preview_image_url,type",
            "user.fields": "username,name",
        }
        # Twitter requires the user id of the *authenticated* account; we
        # fetch /2/users/me to resolve it.
        async with httpx.AsyncClient(timeout=30.0, headers=headers) as cx:
            try:
                me_response = await cx.get(f"{self._BASE}/users/me")
            except httpx.HTTPError as e:
                raise ProviderError(f"twitter request failed: {e}") from e
            if me_response.status_code != 200:
                raise ProviderError(f"twitter {me_response.status_code}: {me_response.text[:200]}")
            me = me_response.json()
            user_id = me.get("data", {}).get("id")
            if not user_id:
                raise ProviderError("could not resolve authenticated user id")

            url = f"{self._BASE}/users/{user_id}/bookmarks"
            while True:
                try:
                    resp = await cx.get(url, params=params)
                except httpx.HTTPError as e:
                    raise ProviderError(f"twitter request failed: {e}") from e
                if resp.status_code != 200:
                    raise ProviderError(f"twitter {resp.status_code}: {resp.text[:200]}")
                body = resp.json()
                for tweet in body.get("data", []) or []:
                    external_id = str(tweet["id"])
                    if since.cursor and external_id == since.cursor:
                        return
                    text = tweet.get("text") or ""
                    yield ProviderItem(
                        external_id=external_id,
                        provider=self.name,
                        user_id=self.user_id,
                        content_type=ContentType.TEXT,
                        payload=tweet,
                        fetched_at=_parse_iso(tweet.get("created_at")) or datetime.now(tz=UTC),
                        title=text[:120] or None,
                        source_url=f"https://x.com/i/web/status/{external_id}",
                    )
                next_token = body.get("meta", {}).get("next_token")
                if not next_token:
                    return
                params["pagination_token"] = next_token


def _parse_iso(s: str | None) -> datetime | None:
    if not s:
        return None
    try:
        return datetime.fromisoformat(s.replace("Z", "+00:00"))
    except ValueError:
        return None
