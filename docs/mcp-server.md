# MCP server

SocialVault's MCP server (`socialvault-mcp`) is the read surface over
the centralized RAW layer. It speaks the
[Model Context Protocol](https://modelcontextprotocol.io) over stdio,
which is what most MCP-compatible desktop clients (Cursor, Continue,
and similar tooling) expect.

## Wiring it into your MCP client

Drop this block into your client's `mcpServers` config (path varies by
client — most clients document it in their settings):

```json
{
  "mcpServers": {
    "socialvault": {
      "command": "socialvault-mcp",
      "env": {
        "VAULT_ROOT": "/Users/<you>/.socialvault",
        "GITHUB_TOKEN": "ghp_…"
      }
    }
  }
}
```

Restart the desktop client. The hammer icon now lists the SocialVault
tools.

## Tools

### `list_providers`
No arguments. Returns every registered provider plugin (built-in and
entry-point-installed).

### `list_items`
Arguments: `user` (required), `provider`, `content_type`, `limit`,
`offset`. Returns lightweight `IndexEntry` records, newest first.

### `search_items`
Arguments: `user` (required), `query` (required), `limit`. Token-overlap
search across title + URL + provider + external_id. Cheap; for deeper
search call `get_item` and let the LLM do the reasoning over the raw
payload.

### `get_item`
Arguments: `user`, `item_id`. Returns the index entry, the original
provider payload (unmodified), and the metadata envelope. Set
`include_payload=false` for a fast metadata-only fetch.

### `get_asset_url`
Arguments: `user`, `item_id`, `expires_seconds`. Returns a URL to the
binary asset (PDF, image, README markdown, etc.). On the local storage
backend the URL is `file://`; on S3 it is a presigned URL.

### `vault_stats`
Argument: `user`. Returns counts per provider and per content type.

### `ingest_now`
Arguments: `user`, `provider`. Runs a *synchronous* ingestion cycle and
returns updated stats. Use this when the user asks the LLM to "go fetch
my latest stars".

## Resources

Resource templates (clients fetch these on demand; we don't enumerate
the per-item resources up front because there can be tens of
thousands):

* `socialvault://{user}/items` → directory listing as JSON.
* `socialvault://{user}/items/{item_id}` → one item's full payload.

## Tested against the official MCP client SDK

`tests/mcp/test_mcp_tools.py` drives the tool implementations directly,
and a smoke test under `scripts/` (not committed; see the README) opens
a real stdio session with `mcp.client.stdio.stdio_client` and asserts
`initialize` + `list_tools` + `call_tool` round-trip cleanly.

## Known issues / future work

* No SSE transport yet. Add `mcp.server.sse` for remote MCP.
* No prompts/completions surface. We rely on the client's reasoning
  ability rather than baking server-side prompts.
* Search is token-overlap only. If a real search is needed, point the
  `RawIndex.search` method at a vector store; the MCP surface stays
  identical.
