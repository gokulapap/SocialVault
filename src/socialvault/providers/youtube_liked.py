"""YouTube liked-videos provider.

Private account data requires OAuth 2.0. A refresh token is exchanged for a
short-lived access token, then the authenticated channel's likes playlist is
resolved and read newest-first. Watch Later is not exposed by this API.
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


@register_provider("youtube")
class YouTubeLikedProvider(SimpleProviderPlugin):
    name = "youtube"

    def __init__(self, user_id: str) -> None:
        super().__init__(user_id)
        self._access_token: str | None = None

    async def authenticate(self) -> AuthContext:
        settings = get_settings()
        if not (
            settings.youtube_client_id
            and settings.youtube_client_secret
            and settings.youtube_refresh_token
        ):
            raise ProviderError(
                "YouTube OAuth is not configured; set YOUTUBE_CLIENT_ID, "
                "YOUTUBE_CLIENT_SECRET, and YOUTUBE_REFRESH_TOKEN"
            )
        try:
            async with httpx.AsyncClient(timeout=15.0) as client:
                response = await client.post(
                    "https://oauth2.googleapis.com/token",
                    data={
                        "client_id": settings.youtube_client_id,
                        "client_secret": settings.youtube_client_secret,
                        "refresh_token": settings.youtube_refresh_token,
                        "grant_type": "refresh_token",
                    },
                )
        except httpx.HTTPError as e:
            raise ProviderError(f"youtube auth request failed: {e}") from e
        if response.status_code != 200:
            raise ProviderError(f"youtube auth {response.status_code}: {response.text[:200]}")
        token = response.json().get("access_token")
        if not token:
            raise ProviderError("youtube auth response did not contain an access token")
        self._access_token = str(token)
        return AuthContext(provider=self.name)

    async def fetch_items(self, since: Checkpoint) -> AsyncIterator[ProviderItem]:
        if not self._access_token:
            await self.authenticate()
        headers = {"Authorization": f"Bearer {self._access_token}"}
        async with httpx.AsyncClient(timeout=30.0, headers=headers) as client:
            try:
                channel_response = await client.get(
                    "https://www.googleapis.com/youtube/v3/channels",
                    params={"part": "contentDetails", "mine": "true"},
                )
            except httpx.HTTPError as e:
                raise ProviderError(f"youtube request failed: {e}") from e
            if channel_response.status_code != 200:
                raise ProviderError(
                    f"youtube {channel_response.status_code}: {channel_response.text[:200]}"
                )
            channels = channel_response.json().get("items", []) or []
            if not channels:
                raise ProviderError("youtube could not resolve the authenticated channel")
            playlist_id = (
                channels[0].get("contentDetails", {}).get("relatedPlaylists", {}).get("likes")
            )
            if not playlist_id:
                raise ProviderError("youtube account did not expose a liked-videos playlist")

            async for item in self._fetch_playlist(client, str(playlist_id), since):
                yield item

    async def _fetch_playlist(
        self,
        client: httpx.AsyncClient,
        playlist_id: str,
        since: Checkpoint,
    ) -> AsyncIterator[ProviderItem]:
        params: dict[str, str | int] = {
            "part": "snippet,contentDetails",
            "maxResults": 50,
            "playlistId": playlist_id,
        }
        while True:
            try:
                response = await client.get(
                    "https://www.googleapis.com/youtube/v3/playlistItems",
                    params=params,
                )
            except httpx.HTTPError as e:
                raise ProviderError(f"youtube request failed: {e}") from e
            if response.status_code != 200:
                raise ProviderError(f"youtube {response.status_code}: {response.text[:200]}")
            body = response.json()
            for api_item in body.get("items", []) or []:
                snippet = api_item.get("snippet", {})
                details = api_item.get("contentDetails", {})
                external_id = str(details.get("videoId") or api_item["id"])
                if since.cursor and external_id == since.cursor:
                    return
                url = f"https://www.youtube.com/watch?v={external_id}"
                yield ProviderItem(
                    external_id=external_id,
                    provider=self.name,
                    user_id=self.user_id,
                    content_type=ContentType.VIDEO,
                    payload=api_item,
                    fetched_at=_parse_iso(snippet.get("publishedAt")) or datetime.now(tz=UTC),
                    title=snippet.get("title"),
                    source_url=url,
                )
            token = body.get("nextPageToken")
            if not token:
                return
            params["pageToken"] = token


def _parse_iso(s: str | None) -> datetime | None:
    if not s:
        return None
    try:
        return datetime.fromisoformat(s.replace("Z", "+00:00"))
    except ValueError:
        return None
