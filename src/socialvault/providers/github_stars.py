"""GitHub starred-repos provider.

Each starred repo is emitted as a `link` item — the README URL is captured
in the payload and the asset (raw README markdown) is downloaded eagerly so
the LinkProcessor has something rich to consume offline.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import AsyncIterator

import httpx

from ..config import get_settings
from ..core.exceptions import ProviderError
from ..core.models import (
    Asset,
    AuthContext,
    Checkpoint,
    ContentType,
    ProviderItem,
)
from ..core.registry import register_provider
from .base import ProviderPlugin


@register_provider("github_stars")
class GitHubStarsProvider(ProviderPlugin):
    name = "github_stars"
    _BASE = "https://api.github.com"

    async def authenticate(self) -> AuthContext:
        if not get_settings().github_token:
            raise ProviderError("GITHUB_TOKEN is not set")
        return AuthContext(provider=self.name)

    def normalize_metadata(self, item: ProviderItem) -> ProviderItem:
        # Trim noisy fields the GitHub API returns by default.
        keep = {
            "id", "full_name", "html_url", "description", "homepage",
            "language", "topics", "stargazers_count", "default_branch",
            "owner", "pushed_at", "created_at", "license",
        }
        item.payload = {k: v for k, v in item.payload.items() if k in keep}
        return item

    async def fetch_items(self, since: Checkpoint) -> AsyncIterator[ProviderItem]:
        token = get_settings().github_token
        if not token:
            raise ProviderError("GITHUB_TOKEN is not set")
        headers = {
            "Authorization": f"Bearer {token}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
        }
        page = int(since.cursor or "1")
        async with httpx.AsyncClient(timeout=30.0, headers=headers) as cx:
            while True:
                resp = await cx.get(
                    f"{self._BASE}/user/starred",
                    params={"per_page": 100, "page": page},
                )
                if resp.status_code != 200:
                    raise ProviderError(f"github {resp.status_code}: {resp.text[:200]}")
                items = resp.json()
                if not items:
                    return
                for repo in items:
                    yield ProviderItem(
                        external_id=str(repo["id"]),
                        provider=self.name,
                        user_id=self.user_id,
                        content_type=ContentType.LINK,
                        payload=repo,
                        fetched_at=_parse_iso(repo.get("pushed_at")) or datetime.now(tz=timezone.utc),
                    )
                page += 1

    async def download_assets(self, item: ProviderItem) -> ProviderItem:
        token = get_settings().github_token
        full_name = item.payload.get("full_name")
        branch = item.payload.get("default_branch") or "main"
        if not full_name or not token:
            return item
        url = f"https://raw.githubusercontent.com/{full_name}/{branch}/README.md"
        try:
            async with httpx.AsyncClient(timeout=20.0) as cx:
                r = await cx.get(url)
                if r.status_code == 200:
                    item.asset = Asset(
                        url=url,
                        filename="README.md",
                        mime="text/markdown",
                        bytes_=r.content,
                    )
        except httpx.HTTPError:
            pass
        return item

    async def checkpoint_sync(self, last_id: str) -> None:  # noqa: D401
        return None


def _parse_iso(s: str | None) -> datetime | None:
    if not s:
        return None
    try:
        return datetime.fromisoformat(s.replace("Z", "+00:00"))
    except ValueError:
        return None
