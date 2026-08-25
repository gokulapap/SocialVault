"""GitHub starred-repos provider.

Each starred repo is emitted as a `link` item. The provider keeps the API
payload intact and optionally stores the repository README as an asset.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from datetime import UTC, datetime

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
        page = 1
        async with httpx.AsyncClient(timeout=30.0, headers=headers) as cx:
            while True:
                try:
                    resp = await cx.get(
                        f"{self._BASE}/user/starred",
                        params={
                            "per_page": 100,
                            "page": page,
                            "sort": "created",
                            "direction": "desc",
                        },
                    )
                except httpx.HTTPError as e:
                    raise ProviderError(f"github request failed: {e}") from e
                if resp.status_code != 200:
                    raise ProviderError(f"github {resp.status_code}: {resp.text[:200]}")
                items = resp.json()
                if not items:
                    return
                for repo in items:
                    external_id = str(repo["id"])
                    if since.cursor and external_id == since.cursor:
                        return
                    yield ProviderItem(
                        external_id=external_id,
                        provider=self.name,
                        user_id=self.user_id,
                        content_type=ContentType.LINK,
                        payload=repo,
                        fetched_at=_parse_iso(repo.get("pushed_at")) or datetime.now(tz=UTC),
                        title=repo.get("full_name"),
                        source_url=repo.get("html_url"),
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


def _parse_iso(s: str | None) -> datetime | None:
    if not s:
        return None
    try:
        return datetime.fromisoformat(s.replace("Z", "+00:00"))
    except ValueError:
        return None
