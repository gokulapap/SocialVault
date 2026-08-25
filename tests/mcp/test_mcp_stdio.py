from __future__ import annotations

import asyncio
import os
import sys

import pytest
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client


@pytest.mark.asyncio
async def test_stdio_protocol_round_trip(vault_root):
    env = os.environ.copy()
    env.update(
        {
            "VAULT_ROOT": str(vault_root),
            "STORAGE_BACKEND": "local",
            "QUEUE_BACKEND": "memory",
            "LOG_FORMAT": "json",
        }
    )
    parameters = StdioServerParameters(
        command=sys.executable,
        args=["-m", "socialvault.mcp.server"],
        env=env,
    )

    async with asyncio.timeout(15):
        async with stdio_client(parameters) as (reader, writer):
            async with ClientSession(reader, writer) as session:
                await session.initialize()
                tools = await session.list_tools()

    names = {tool.name for tool in tools.tools}
    assert {"list_items", "search_items", "get_item", "ingest_now"} <= names
