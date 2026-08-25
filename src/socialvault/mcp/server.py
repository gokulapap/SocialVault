"""MCP server.

Exposes the centralized RAW vault as an MCP server so any MCP-compatible
client (Cursor, Continue, and other LLM-driven tooling) can browse and
read everything you've saved across providers.

Tools
-----
* `list_providers`              — show all registered provider plugins.
* `list_items`                  — paginated list of saved items (filter
                                   by provider / content_type).
* `search_items`                — keyword search over title / url /
                                   external_id / provider.
* `get_item`                    — full payload + metadata for one item.
* `get_asset_url`               — signed URL for the item's binary asset
                                   (when the storage backend supports it).
* `vault_stats`                 — counts by provider / content type.
* `ingest_now`                  — kick a synchronous ingestion cycle for
                                   one provider / user.

Resources
---------
* `socialvault://{user}/items`             — directory listing.
* `socialvault://{user}/items/{item_id}`   — one item's payload as JSON.

Transport
---------
The supported transport is **stdio**, which is what local MCP desktop clients
expect. Remote HTTP transport and authentication are not implemented.
"""

from __future__ import annotations

import asyncio
import json
from typing import Any

from mcp import types
from mcp.server import Server
from mcp.server.stdio import stdio_server

from ..config import get_settings
from ..core.exceptions import PluginNotFound
from ..core.models import ContentType, IndexEntry, RawRef
from ..core.registry import list_providers, load_provider
from ..logging import get_logger
from ..orchestration.memory_queue import MemoryQueue
from ..orchestration.workers import INGEST_QUEUE, IngestionWorker, drain_until_idle
from ..raw.index import RawIndex, VaultStats
from ..raw.reader import RawReader
from ..storage.factory import get_storage

log = get_logger(__name__)


# ---------------------------------------------------------------------------
# Tool input schemas — kept literal here rather than auto-generated so the
# user sees exactly what parameters their MCP client will get prompted with.
# ---------------------------------------------------------------------------

_USER_PROP = {"type": "string", "description": "Vault user namespace (e.g. 'gokul')."}
_PROVIDER_PROP = {"type": "string", "description": "Provider name. Optional."}
_CT_PROP = {
    "type": "string",
    "enum": [c.value for c in ContentType],
    "description": "Content type filter. Optional.",
}

_TOOL_SCHEMAS: dict[str, dict[str, Any]] = {
    "list_providers": {
        "type": "object",
        "properties": {},
        "additionalProperties": False,
    },
    "list_items": {
        "type": "object",
        "properties": {
            "user": _USER_PROP,
            "provider": _PROVIDER_PROP,
            "content_type": _CT_PROP,
            "limit": {"type": "integer", "minimum": 1, "maximum": 200, "default": 50},
            "offset": {"type": "integer", "minimum": 0, "default": 0},
        },
        "required": ["user"],
        "additionalProperties": False,
    },
    "search_items": {
        "type": "object",
        "properties": {
            "user": _USER_PROP,
            "query": {"type": "string", "minLength": 1},
            "limit": {"type": "integer", "minimum": 1, "maximum": 100, "default": 20},
        },
        "required": ["user", "query"],
        "additionalProperties": False,
    },
    "get_item": {
        "type": "object",
        "properties": {
            "user": _USER_PROP,
            "item_id": {"type": "string"},
            "include_payload": {"type": "boolean", "default": True},
        },
        "required": ["user", "item_id"],
        "additionalProperties": False,
    },
    "get_asset_url": {
        "type": "object",
        "properties": {
            "user": _USER_PROP,
            "item_id": {"type": "string"},
            "expires_seconds": {"type": "integer", "minimum": 30, "maximum": 3600, "default": 300},
        },
        "required": ["user", "item_id"],
        "additionalProperties": False,
    },
    "vault_stats": {
        "type": "object",
        "properties": {"user": _USER_PROP},
        "required": ["user"],
        "additionalProperties": False,
    },
    "ingest_now": {
        "type": "object",
        "properties": {
            "user": _USER_PROP,
            "provider": {"type": "string", "description": "Provider name (must be registered)."},
        },
        "required": ["user", "provider"],
        "additionalProperties": False,
    },
}


def build_server() -> Server:
    """Construct (but do not run) the MCP server.

    Split out from `run_stdio` so unit tests can drive the handlers
    directly without spinning up stdio.
    """
    server: Server = Server("socialvault")

    @server.list_tools()  # type: ignore[no-untyped-call,untyped-decorator]
    async def _list_tools() -> list[types.Tool]:
        return [
            types.Tool(
                name="list_providers",
                description=(
                    "List every provider plugin registered with this SocialVault "
                    "instance. Use this to see what data sources are available "
                    "before calling ingest_now."
                ),
                inputSchema=_TOOL_SCHEMAS["list_providers"],
            ),
            types.Tool(
                name="list_items",
                description=(
                    "List saved items from the centralized vault, newest first. "
                    "Optionally filter by provider and/or content_type. "
                    "Returns lightweight index entries; call get_item for the "
                    "full provider payload."
                ),
                inputSchema=_TOOL_SCHEMAS["list_items"],
            ),
            types.Tool(
                name="search_items",
                description=(
                    "Token-overlap search across saved items' titles, source "
                    "URLs, provider, and external ids. Cheap; for deeper "
                    "search call get_item and let the LLM reason over the "
                    "raw payload."
                ),
                inputSchema=_TOOL_SCHEMAS["search_items"],
            ),
            types.Tool(
                name="get_item",
                description=(
                    "Return one item's index entry plus the original provider "
                    "payload (raw.json). Set include_payload=false for a fast "
                    "metadata-only fetch."
                ),
                inputSchema=_TOOL_SCHEMAS["get_item"],
            ),
            types.Tool(
                name="get_asset_url",
                description=(
                    "Get a (signed where applicable) URL for the item's binary "
                    "asset — the original PDF, image, README markdown, etc. "
                    "Returns null if the item has no asset."
                ),
                inputSchema=_TOOL_SCHEMAS["get_asset_url"],
            ),
            types.Tool(
                name="vault_stats",
                description="Counts of items per provider and per content type.",
                inputSchema=_TOOL_SCHEMAS["vault_stats"],
            ),
            types.Tool(
                name="ingest_now",
                description=(
                    "Run a synchronous ingestion cycle for one provider / user. "
                    "Persists new items into the centralized RAW layer and "
                    "updates the item index. Idempotent — re-ingesting an "
                    "already-saved item is a no-op."
                ),
                inputSchema=_TOOL_SCHEMAS["ingest_now"],
            ),
        ]

    @server.call_tool()  # type: ignore[untyped-decorator]
    async def _call_tool(name: str, arguments: dict[str, Any]) -> list[types.ContentBlock]:
        try:
            result = await _dispatch(name, arguments or {})
        except PluginNotFound as e:
            return [types.TextContent(type="text", text=f"error: {e}")]
        except Exception as e:
            log.exception("mcp.tool_failed", tool=name)
            return [types.TextContent(type="text", text=f"error: {type(e).__name__}: {e}")]
        return [types.TextContent(type="text", text=json.dumps(result, indent=2, default=str))]

    @server.list_resources()  # type: ignore[no-untyped-call,untyped-decorator]
    async def _list_resources() -> list[types.Resource]:
        # We don't enumerate per-item resources here — that could be tens
        # of thousands and clients fetch them on demand. The directory
        # template is enough for discovery.
        return []

    @server.list_resource_templates()  # type: ignore[no-untyped-call,untyped-decorator]
    async def _list_resource_templates() -> list[types.ResourceTemplate]:
        return [
            types.ResourceTemplate(
                uriTemplate="socialvault://{user}/items/{item_id}",
                name="vault item",
                description="A single saved item (provider payload as JSON).",
                mimeType="application/json",
            ),
            types.ResourceTemplate(
                uriTemplate="socialvault://{user}/items",
                name="vault items directory",
                description="Listing of saved items for a user.",
                mimeType="application/json",
            ),
        ]

    @server.read_resource()  # type: ignore[no-untyped-call,untyped-decorator]
    async def _read_resource(uri: Any) -> str:
        s = str(uri)
        if not s.startswith("socialvault://"):
            raise ValueError(f"unsupported uri: {s}")
        rest = s[len("socialvault://") :]
        parts = rest.split("/")
        # socialvault://{user}/items[/{item_id}]
        if len(parts) < 2 or parts[1] != "items":
            raise ValueError(f"unsupported uri: {s}")
        user = parts[0]
        if len(parts) == 2:
            entries = RawIndex(get_storage()).list(user, limit=200)
            return json.dumps([e.model_dump(mode="json") for e in entries], default=str)
        item_id = parts[2]
        result = await _get_item(user=user, item_id=item_id, include_payload=True)
        return json.dumps(result, default=str)

    return server


# ---------------------------------------------------------------------------
# Tool implementations — kept as plain async functions so they're testable
# without going through MCP framing.
# ---------------------------------------------------------------------------


async def _dispatch(name: str, args: dict[str, Any]) -> Any:
    if name == "list_providers":
        return _list_providers()
    if name == "list_items":
        return _list_items(**args)
    if name == "search_items":
        return _search_items(**args)
    if name == "get_item":
        return await _get_item(**args)
    if name == "get_asset_url":
        return _get_asset_url(**args)
    if name == "vault_stats":
        return _vault_stats(**args)
    if name == "ingest_now":
        return await _ingest_now(**args)
    raise ValueError(f"unknown tool: {name}")


def _list_providers() -> dict[str, Any]:
    return {
        "providers": [
            {"name": n, "class": f"{c.__module__}.{c.__name__}"}
            for n, c in sorted(list_providers().items())
        ]
    }


def _list_items(
    user: str,
    provider: str | None = None,
    content_type: str | None = None,
    limit: int = 50,
    offset: int = 0,
) -> dict[str, Any]:
    ct = ContentType(content_type) if content_type else None
    entries = RawIndex(get_storage()).list(
        user, provider=provider, content_type=ct, limit=limit, offset=offset
    )
    return {
        "items": [e.model_dump(mode="json") for e in entries],
        "limit": limit,
        "offset": offset,
        "count": len(entries),
    }


def _search_items(user: str, query: str, limit: int = 20) -> dict[str, Any]:
    entries = RawIndex(get_storage()).search(user, query, limit=limit)
    return {
        "query": query,
        "items": [e.model_dump(mode="json") for e in entries],
        "count": len(entries),
    }


async def _get_item(user: str, item_id: str, include_payload: bool = True) -> dict[str, Any]:
    storage = get_storage()
    entry = RawIndex(storage).get(user, item_id)
    if entry is None:
        return {"error": "not_found", "item_id": item_id}
    out: dict[str, Any] = {"item": entry.model_dump(mode="json")}
    if include_payload:
        reader = RawReader(storage)
        try:
            out["payload"] = reader.read_payload(_ref_from(entry))
        except Exception as e:
            out["payload_error"] = str(e)
        try:
            out["metadata"] = reader.read_metadata(_ref_from(entry)).model_dump(mode="json")
        except Exception as e:
            out["metadata_error"] = str(e)
    return out


def _get_asset_url(user: str, item_id: str, expires_seconds: int = 300) -> dict[str, Any]:
    storage = get_storage()
    entry = RawIndex(storage).get(user, item_id)
    if entry is None:
        return {"error": "not_found", "item_id": item_id}
    if not entry.has_asset or not entry.asset_filename:
        return {"item_id": item_id, "url": None, "reason": "no_asset"}
    asset_path = f"{entry.raw_path}/{entry.asset_filename}"
    return {
        "item_id": item_id,
        "url": storage.signed_url(asset_path, expires_seconds=expires_seconds),
        "expires_seconds": expires_seconds,
        "filename": entry.asset_filename,
        "mime": entry.asset_mime,
        "bytes": entry.asset_bytes,
    }


def _vault_stats(user: str) -> VaultStats:
    return RawIndex(get_storage()).stats(user)


async def _ingest_now(user: str, provider: str) -> dict[str, Any]:
    # Make sure the provider is loadable up-front so the error is surfaced
    # cleanly to the MCP client, not buried in a worker exception.
    load_provider(provider)
    storage = get_storage()
    queue = MemoryQueue()
    worker = IngestionWorker(queue, storage)
    await worker.kick(provider, user)
    timeout = get_settings().ingest_timeout_seconds
    await asyncio.wait_for(drain_until_idle([worker], queue, qs=[INGEST_QUEUE]), timeout=timeout)
    if worker.failures:
        _, error = worker.failures[-1]
        raise RuntimeError(f"ingestion failed: {error}")
    return {"ok": True, "user": user, "provider": provider, "stats": _vault_stats(user)}


# ---------------------------------------------------------------------------
# Internals
# ---------------------------------------------------------------------------


def _ref_from(entry: IndexEntry) -> RawRef:
    return RawRef(
        user_id=entry.user_id,
        provider=entry.provider,
        content_type=entry.content_type,
        raw_id=entry.raw_id,
        path=entry.raw_path,
    )


# ---------------------------------------------------------------------------
# stdio entrypoint
# ---------------------------------------------------------------------------


async def run_stdio() -> None:
    # Configure logging FIRST so the start-banner log doesn't escape onto
    # stdout. configure_logging() pins the stream to stderr; MCP owns stdout.
    from ..logging import configure_logging

    s = get_settings()
    configure_logging(s.log_level)
    log.info(
        "mcp.start",
        storage=s.storage_backend,
        vault=str(s.vault_root),
        providers=sorted(list_providers()),
    )
    server = build_server()
    async with stdio_server() as (reader, writer):
        await server.run(reader, writer, server.create_initialization_options())


def main() -> None:
    """Console-script entrypoint: `socialvault-mcp`."""
    asyncio.run(run_stdio())


if __name__ == "__main__":
    main()
