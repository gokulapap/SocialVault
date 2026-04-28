"""Reddit saved-items provider.

Implements OAuth2 refresh-token flow against `https://oauth.reddit.com/`,
then iterates `/user/{me}/saved` pages."""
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


@register_provider("reddit_saved")
class RedditSavedProvider(SimpleProviderPlugin):
    name = "reddit_saved"

    async def authenticate(self) -> AuthContext:
        s = get_settings()
        if not (s.reddit_client_id and s.reddit_client_secret and s.reddit_refresh_token):
            raise ProviderError("Reddit credentials are not fully configured")
        async with httpx.AsyncClient(timeout=15.0) as cx:
            r = await cx.post(
                "https://www.reddit.com/api/v1/access_token",
                data={"grant_type": "refresh_token", "refresh_token": s.reddit_refresh_token},
                auth=(s.reddit_client_id, s.reddit_client_secret),
                headers={"User-Agent": "socialvault/0.1"},
            )
            if r.status_code != 200:
                raise ProviderError(f"reddit auth {r.status_code}: {r.text[:200]}")
            tok = r.json()
        return AuthContext(provider=self.name, expires_at=None, **{"access_token": tok["access_token"]})

    async def fetch_items(self, since: Checkpoint) -> AsyncIterator[ProviderItem]:
        ctx = await self.authenticate()
        access_token = getattr(ctx, "access_token", None) or ctx.model_dump().get("access_token")
        headers = {
            "Authorization": f"Bearer {access_token}",
            "User-Agent": "socialvault/0.1",
        }
        after = since.cursor
        async with httpx.AsyncClient(timeout=30.0, headers=headers) as cx:
            me = (await cx.get("https://oauth.reddit.com/api/v1/me")).json()
            uname = me.get("name")
            if not uname:
                raise ProviderError("could not resolve reddit username")
            while True:
                params = {"limit": 100}
                if after:
                    params["after"] = after
                r = await cx.get(f"https://oauth.reddit.com/user/{uname}/saved", params=params)
                if r.status_code != 200:
                    raise ProviderError(f"reddit {r.status_code}: {r.text[:200]}")
                body = r.json().get("data", {})
                children = body.get("children", []) or []
                if not children:
                    return
                for c in children:
                    kind = c.get("kind")  # t1=comment, t3=link
                    d = c.get("data", {})
                    ct = ContentType.LINK if kind == "t3" else ContentType.TEXT
                    yield ProviderItem(
                        external_id=str(d.get("id")),
                        provider=self.name,
                        user_id=self.user_id,
                        content_type=ct,
                        payload=d,
                        fetched_at=datetime.fromtimestamp(d.get("created_utc", 0), tz=timezone.utc)
                        if d.get("created_utc")
                        else datetime.now(tz=timezone.utc),
                    )
                after = body.get("after")
                if not after:
                    return

    async def checkpoint_sync(self, last_id: str) -> None:  # noqa: D401
        return None
