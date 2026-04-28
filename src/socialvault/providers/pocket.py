"""Pocket saved-articles provider.

Uses the v3 `/get` endpoint. Items are emitted as `link` and the article
HTML is *not* fetched here — that is the LinkProcessor's job downstream
(the URL alone is enough for the RAW record).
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


@register_provider("pocket")
class PocketProvider(SimpleProviderPlugin):
    name = "pocket"

    async def authenticate(self) -> AuthContext:
        s = get_settings()
        if not (s.pocket_consumer_key and s.pocket_access_token):
            raise ProviderError("Pocket credentials are not configured")
        return AuthContext(provider=self.name)

    async def fetch_items(self, since: Checkpoint) -> AsyncIterator[ProviderItem]:
        s = get_settings()
        body = {
            "consumer_key": s.pocket_consumer_key,
            "access_token": s.pocket_access_token,
            "state": "all",
            "detailType": "complete",
            "sort": "newest",
            "count": 100,
        }
        if since.cursor:
            body["since"] = since.cursor
        async with httpx.AsyncClient(timeout=30.0) as cx:
            r = await cx.post("https://getpocket.com/v3/get", json=body)
            if r.status_code != 200:
                raise ProviderError(f"pocket {r.status_code}: {r.text[:200]}")
            data = r.json()
        for _id, item in (data.get("list") or {}).items():
            yield ProviderItem(
                external_id=str(item.get("item_id") or _id),
                provider=self.name,
                user_id=self.user_id,
                content_type=ContentType.LINK,
                payload=item,
                fetched_at=datetime.fromtimestamp(int(item.get("time_added", 0)), tz=timezone.utc)
                if item.get("time_added")
                else datetime.now(tz=timezone.utc),
            )

    async def checkpoint_sync(self, last_id: str) -> None:  # noqa: D401
        return None
