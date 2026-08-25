from __future__ import annotations

import pytest
import respx
from httpx import Response

from socialvault.config import get_settings
from socialvault.core.models import Checkpoint
from socialvault.providers.github_stars import GitHubStarsProvider
from socialvault.providers.reddit_saved import RedditSavedProvider
from socialvault.providers.twitter import TwitterBookmarksProvider
from socialvault.providers.youtube_liked import YouTubeLikedProvider


@pytest.fixture(autouse=True)
def _clear_settings_cache():
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


async def _collect(provider, cursor: str):
    checkpoint = Checkpoint(
        user_id=provider.user_id,
        provider=provider.name,
        cursor=cursor,
    )
    return [item async for item in provider.fetch_items(checkpoint)]


@pytest.mark.asyncio
@respx.mock
async def test_github_stops_at_external_id_checkpoint(monkeypatch):
    monkeypatch.setenv("GITHUB_TOKEN", "token")
    get_settings.cache_clear()
    respx.get("https://api.github.com/user/starred").mock(
        return_value=Response(
            200,
            json=[
                {"id": 3, "full_name": "org/new", "html_url": "https://github.com/org/new"},
                {"id": 2, "full_name": "org/seen", "html_url": "https://github.com/org/seen"},
                {"id": 1, "full_name": "org/old", "html_url": "https://github.com/org/old"},
            ],
        )
    )

    items = await _collect(GitHubStarsProvider("u1"), "2")

    assert [item.external_id for item in items] == ["3"]
    assert items[0].title == "org/new"


@pytest.mark.asyncio
@respx.mock
async def test_twitter_uses_user_token_and_external_id_checkpoint(monkeypatch):
    monkeypatch.setenv("TWITTER_BEARER_TOKEN", "user-token")
    get_settings.cache_clear()
    respx.get("https://api.twitter.com/2/users/me").mock(
        return_value=Response(200, json={"data": {"id": "account"}})
    )
    respx.get("https://api.twitter.com/2/users/account/bookmarks").mock(
        return_value=Response(
            200,
            json={"data": [{"id": "3", "text": "new"}, {"id": "2", "text": "seen"}]},
        )
    )

    items = await _collect(TwitterBookmarksProvider("u1"), "2")

    assert [item.external_id for item in items] == ["3"]
    assert items[0].source_url == "https://x.com/i/web/status/3"


@pytest.mark.asyncio
@respx.mock
async def test_reddit_reuses_authenticated_token_and_stops_at_checkpoint(monkeypatch):
    monkeypatch.setenv("REDDIT_CLIENT_ID", "client")
    monkeypatch.setenv("REDDIT_CLIENT_SECRET", "secret")
    monkeypatch.setenv("REDDIT_REFRESH_TOKEN", "refresh")
    get_settings.cache_clear()
    token_route = respx.post("https://www.reddit.com/api/v1/access_token").mock(
        return_value=Response(200, json={"access_token": "access"})
    )
    respx.get("https://oauth.reddit.com/api/v1/me").mock(
        return_value=Response(200, json={"name": "person"})
    )
    respx.get("https://oauth.reddit.com/user/person/saved").mock(
        return_value=Response(
            200,
            json={
                "data": {
                    "children": [
                        {"kind": "t3", "data": {"id": "3", "title": "new"}},
                        {"kind": "t3", "data": {"id": "2", "title": "seen"}},
                    ],
                    "after": None,
                }
            },
        )
    )
    provider = RedditSavedProvider("u1")
    await provider.authenticate()

    items = await _collect(provider, "2")

    assert [item.external_id for item in items] == ["3"]
    assert token_route.call_count == 1


@pytest.mark.asyncio
@respx.mock
async def test_youtube_refreshes_oauth_and_resolves_likes_playlist(monkeypatch):
    monkeypatch.setenv("YOUTUBE_CLIENT_ID", "client")
    monkeypatch.setenv("YOUTUBE_CLIENT_SECRET", "secret")
    monkeypatch.setenv("YOUTUBE_REFRESH_TOKEN", "refresh")
    get_settings.cache_clear()
    respx.post("https://oauth2.googleapis.com/token").mock(
        return_value=Response(200, json={"access_token": "access"})
    )
    respx.get("https://www.googleapis.com/youtube/v3/channels").mock(
        return_value=Response(
            200,
            json={"items": [{"contentDetails": {"relatedPlaylists": {"likes": "LIKES"}}}]},
        )
    )
    respx.get("https://www.googleapis.com/youtube/v3/playlistItems").mock(
        return_value=Response(
            200,
            json={
                "items": [
                    {
                        "id": "playlist-3",
                        "snippet": {"title": "new"},
                        "contentDetails": {"videoId": "3"},
                    },
                    {
                        "id": "playlist-2",
                        "snippet": {"title": "seen"},
                        "contentDetails": {"videoId": "2"},
                    },
                ]
            },
        )
    )
    provider = YouTubeLikedProvider("u1")
    await provider.authenticate()

    items = await _collect(provider, "2")

    assert [item.external_id for item in items] == ["3"]
    assert items[0].payload["id"] == "playlist-3"
