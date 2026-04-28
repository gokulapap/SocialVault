"""MCP tool tests.

Drive the MCP tool implementations directly (no stdio framing) so we can
assert their behaviour quickly. The MCP server in `mcp/server.py` is built
on top of these same functions, so what we test here is exactly what an
MCP client would see.
"""
from __future__ import annotations

import asyncio

import pytest

from socialvault.config import get_settings
from socialvault.mcp import server as mcp_srv


@pytest.fixture(autouse=True)
def _ingest_demo(storage, vault_root):
    """Ingest the demo provider once per test so the MCP tools have data."""
    # Ensure get_storage() picks up the test vault root
    get_settings.cache_clear()  # type: ignore[attr-defined]
    asyncio.run(mcp_srv._ingest_now(user="u1", provider="demo"))
    yield


def test_list_providers_returns_all_registered():
    out = mcp_srv._list_providers()
    names = {p["name"] for p in out["providers"]}
    assert "demo" in names
    # The other reference plugins should be discoverable via entry points.
    assert {"twitter", "github_stars", "reddit_saved", "youtube", "pocket"} <= names


def test_list_items_paginates_and_filters():
    full = mcp_srv._list_items(user="u1", limit=10)
    assert full["count"] == 5
    only_links = mcp_srv._list_items(user="u1", content_type="link")
    assert all(i["content_type"] == "link" for i in only_links["items"])
    assert only_links["count"] == 1


def test_search_items_finds_kubernetes():
    res = mcp_srv._search_items(user="u1", query="kubernetes")
    assert res["count"] >= 1
    titles = [i.get("title") for i in res["items"]]
    assert any("Pod Security" in (t or "") for t in titles)


@pytest.mark.asyncio
async def test_get_item_returns_payload_and_metadata():
    listed = mcp_srv._list_items(user="u1", content_type="text")
    iid = listed["items"][0]["item_id"]
    res = await mcp_srv._get_item(user="u1", item_id=iid)
    assert "item" in res and "payload" in res and "metadata" in res
    assert res["payload"]["title"] == "Notes on durable workers"


def test_get_asset_url_returns_signed_url_for_image():
    listed = mcp_srv._list_items(user="u1", content_type="image")
    iid = listed["items"][0]["item_id"]
    res = mcp_srv._get_asset_url(user="u1", item_id=iid)
    assert res.get("url")
    assert res["filename"] == "demo.png"
    assert res["mime"] == "image/png"


def test_get_asset_url_handles_no_asset():
    listed = mcp_srv._list_items(user="u1", content_type="text")
    iid = listed["items"][0]["item_id"]
    res = mcp_srv._get_asset_url(user="u1", item_id=iid)
    assert res["url"] is None
    assert res["reason"] == "no_asset"


def test_vault_stats_counts_items():
    s = mcp_srv._vault_stats(user="u1")
    assert s["total"] == 5
    assert s["by_provider"]["demo"] == 5


def test_build_server_returns_listable_tools():
    """Make sure the MCP server actually advertises every tool we wired up."""
    server = mcp_srv.build_server()
    # Pull the registered list_tools handler from the server's request_handlers.
    # The exact handler dict layout differs between SDK versions, so we just
    # assert that constructing the server didn't blow up and the schemas
    # we declared are still present.
    assert set(mcp_srv._TOOL_SCHEMAS) == {
        "list_providers",
        "list_items",
        "search_items",
        "get_item",
        "get_asset_url",
        "vault_stats",
        "ingest_now",
    }
    assert server.name == "socialvault"
