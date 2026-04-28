"""YouTube liked / watch-later provider.

Uses the YouTube Data API v3 with an API key. Items are emitted as `video`
content type — the VideoProcessor handles transcript fetching downstream.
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


@register_provider("youtube")
class YouTubeLikedProvider(SimpleProviderPlugin):
    name = "youtube"

    async def authenticate(self) -> AuthContext:
        if not get_settings().youtube_api_key:
            raise ProviderError("YOUTUBE_API_KEY is not set")
        return AuthContext(provider=self.name)

    async def fetch_items(self, since: Checkpoint) -> AsyncIterator[ProviderItem]:
        key = get_settings().youtube_api_key
        if not key:
            raise ProviderError("YOUTUBE_API_KEY is not set")
        # The "LL" playlist is "Liked videos" for the authenticated user.
        params: dict = {
            "part": "snippet,contentDetails",
            "maxResults": 50,
            "playlistId": "LL",
            "key": key,
        }
        if since.cursor:
            params["pageToken"] = since.cursor
        async with httpx.AsyncClient(timeout=30.0) as cx:
            while True:
                r = await cx.get("https://www.googleapis.com/youtube/v3/playlistItems", params=params)
                if r.status_code != 200:
                    raise ProviderError(f"youtube {r.status_code}: {r.text[:200]}")
                body = r.json()
                for it in body.get("items", []) or []:
                    snip = it.get("snippet", {})
                    cd = it.get("contentDetails", {})
                    yield ProviderItem(
                        external_id=str(cd.get("videoId") or it["id"]),
                        provider=self.name,
                        user_id=self.user_id,
                        content_type=ContentType.VIDEO,
                        payload={
                            "id": cd.get("videoId"),
                            "title": snip.get("title"),
                            "description": snip.get("description"),
                            "channel": snip.get("channelTitle"),
                            "published_at": snip.get("publishedAt"),
                            "thumbnails": snip.get("thumbnails", {}),
                            "url": f"https://www.youtube.com/watch?v={cd.get('videoId')}",
                        },
                        fetched_at=_parse_iso(snip.get("publishedAt"))
                        or datetime.now(tz=timezone.utc),
                    )
                token = body.get("nextPageToken")
                if not token:
                    return
                params["pageToken"] = token

    async def checkpoint_sync(self, last_id: str) -> None:  # noqa: D401
        return None


def _parse_iso(s: str | None) -> datetime | None:
    if not s:
        return None
    try:
        return datetime.fromisoformat(s.replace("Z", "+00:00"))
    except ValueError:
        return None
