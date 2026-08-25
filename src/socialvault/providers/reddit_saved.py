"""Reddit saved-items provider.

Implements OAuth2 refresh-token flow against `https://oauth.reddit.com/`,
then iterates `/user/{me}/saved` pages."""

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


@register_provider("reddit_saved")
class RedditSavedProvider(SimpleProviderPlugin):
    name = "reddit_saved"

    def __init__(self, user_id: str) -> None:
        super().__init__(user_id)
        self._access_token: str | None = None

    async def authenticate(self) -> AuthContext:
        s = get_settings()
        if not (s.reddit_client_id and s.reddit_client_secret and s.reddit_refresh_token):
            raise ProviderError("Reddit credentials are not fully configured")
        try:
            async with httpx.AsyncClient(timeout=15.0) as cx:
                r = await cx.post(
                    "https://www.reddit.com/api/v1/access_token",
                    data={"grant_type": "refresh_token", "refresh_token": s.reddit_refresh_token},
                    auth=(s.reddit_client_id, s.reddit_client_secret),
                    headers={"User-Agent": "socialvault/0.2"},
                )
        except httpx.HTTPError as e:
            raise ProviderError(f"reddit auth request failed: {e}") from e
        if r.status_code != 200:
            raise ProviderError(f"reddit auth {r.status_code}: {r.text[:200]}")
        token = r.json().get("access_token")
        if not token:
            raise ProviderError("reddit auth response did not contain an access token")
        self._access_token = str(token)
        return AuthContext(provider=self.name, expires_at=None)

    async def fetch_items(self, since: Checkpoint) -> AsyncIterator[ProviderItem]:
        if not self._access_token:
            await self.authenticate()
        headers = {
            "Authorization": f"Bearer {self._access_token}",
            "User-Agent": "socialvault/0.2",
        }
        after: str | None = None
        async with httpx.AsyncClient(timeout=30.0, headers=headers) as cx:
            try:
                me_response = await cx.get("https://oauth.reddit.com/api/v1/me")
            except httpx.HTTPError as e:
                raise ProviderError(f"reddit request failed: {e}") from e
            if me_response.status_code != 200:
                raise ProviderError(f"reddit {me_response.status_code}: {me_response.text[:200]}")
            me = me_response.json()
            uname = me.get("name")
            if not uname:
                raise ProviderError("could not resolve reddit username")
            while True:
                params: dict[str, str | int] = {"limit": 100}
                if after:
                    params["after"] = after
                try:
                    r = await cx.get(
                        f"https://oauth.reddit.com/user/{uname}/saved",
                        params=params,
                    )
                except httpx.HTTPError as e:
                    raise ProviderError(f"reddit request failed: {e}") from e
                if r.status_code != 200:
                    raise ProviderError(f"reddit {r.status_code}: {r.text[:200]}")
                body = r.json().get("data", {})
                children = body.get("children", []) or []
                if not children:
                    return
                for c in children:
                    kind = c.get("kind")  # t1=comment, t3=link
                    d = c.get("data", {})
                    if not d.get("id"):
                        continue
                    external_id = str(d["id"])
                    if since.cursor and external_id == since.cursor:
                        return
                    ct = ContentType.LINK if kind == "t3" else ContentType.TEXT
                    permalink = d.get("permalink")
                    source_url = (
                        f"https://www.reddit.com{permalink}"
                        if permalink and str(permalink).startswith("/")
                        else d.get("url")
                    )
                    yield ProviderItem(
                        external_id=external_id,
                        provider=self.name,
                        user_id=self.user_id,
                        content_type=ct,
                        payload=d,
                        fetched_at=datetime.fromtimestamp(d.get("created_utc", 0), tz=UTC)
                        if d.get("created_utc")
                        else datetime.now(tz=UTC),
                        title=d.get("title") or (d.get("body") or "")[:120] or None,
                        source_url=source_url,
                    )
                after = body.get("after")
                if not after:
                    return
