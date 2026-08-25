# SocialVault

SocialVault collects resources you saved across supported services, preserves
each provider payload in an immutable local or S3-backed RAW vault, and exposes
the vault through a Model Context Protocol (MCP) server.

The project deliberately does not summarize, embed, or rewrite saved content.
The original provider payload is the source of truth; display metadata is kept
in a rebuildable index beside it.

## What works

- Python 3.11 local setup with an isolated virtual environment.
- Demo ingestion with no credentials or network access.
- GitHub stars, Reddit saved items, X/Twitter bookmarks, and YouTube liked
  videos through their current APIs.
- Immutable local filesystem storage and atomic conditional S3 writes.
- Memory or Redis ingestion queues, retry handling, checkpoints, and a DLQ.
- CLI list, search, get, stats, diagnose, reindex, enqueue, and worker commands.
- MCP tools and resources over stdio, verified with the official Python client.
- Docker Compose for Redis, demo ingestion, and an attachable MCP process.
- A correctness-first Kubernetes worker template with one index writer.

Pocket is not advertised as a provider because Mozilla shut down Pocket and
its API in 2025. YouTube uses OAuth refresh credentials because an API key
cannot read private liked-video data.

## Quick start

```bash
git clone <repository-url> SocialVault
cd SocialVault

python3.11 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install -e ".[dev]"

cp .env.example .env
socialvault doctor
socialvault ingest --provider demo --user demo
socialvault list --user demo
socialvault search --user demo kubernetes
socialvault stats --user demo
```

The default vault is `./.vault`. It is ignored by Git, and clean/build commands
do not delete it.

For a guided install, real-provider credentials, Docker, MCP client examples,
and troubleshooting, read [docs/setup.md](docs/setup.md).

## Main commands

```text
socialvault doctor
socialvault providers list
socialvault ingest  --provider demo --user demo
socialvault list    --user demo [--provider demo] [--type link] [--json]
socialvault search  --user demo "query" [--json]
socialvault get     --user demo --id ITEM_ID
socialvault stats   --user demo [--json]
socialvault verify  --user demo [--json]
socialvault reindex --user demo
socialvault dlq     --user demo --tail 20

# Durable Redis mode
socialvault worker
socialvault enqueue --provider github_stars --user demo

# MCP stdio server
socialvault-mcp
socialvault mcp serve
```

`socialvault ingest` is the simplest synchronous path: it queues one cycle,
runs a worker in the same process, and exits non-zero if ingestion fails.
`worker` plus `enqueue` is the durable Redis deployment path.

## MCP client configuration

Use absolute paths because desktop clients do not inherit an activated shell
virtual environment:

```json
{
  "mcpServers": {
    "socialvault": {
      "command": "/absolute/path/to/SocialVault/.venv/bin/socialvault-mcp",
      "env": {
        "VAULT_ROOT": "/absolute/path/to/SocialVault/.vault",
        "STORAGE_BACKEND": "local",
        "QUEUE_BACKEND": "memory"
      }
    }
  }
}
```

The server exposes:

| Tool | Purpose |
|---|---|
| `list_providers` | Discover installed provider plugins. |
| `list_items` | List and filter lightweight index entries. |
| `search_items` | Search title, URL, provider, type, and external ID. |
| `get_item` | Read an index entry, immutable metadata, and RAW payload. |
| `get_asset_url` | Return a local file URL or S3 presigned URL. |
| `vault_stats` | Count items by provider and content type. |
| `ingest_now` | Run one synchronous provider cycle. |

Resource templates:

- `socialvault://{user}/items`
- `socialvault://{user}/items/{item_id}`

## Architecture

```text
provider plugins
      |
      v
memory / Redis queue -> ingestion worker -> immutable RAW records
                                             |
                                             +-> rebuildable JSON index
                                                        |
                                                        v
                                               CLI + MCP stdio server
```

Vault layout:

```text
vault/{user}/raw/{provider}/{type}/YYYY/MM/DD/{raw_id}/
  raw.json
  metadata.json
  optional-asset

vault/{user}/index/items.json
vault/{user}/index/checkpoints.json
vault/{user}/index/dlq.jsonl
```

The payload hash determines `raw_id`. Deduplication is scoped to the same user,
provider, and content type. Re-ingesting identical content on a later date
returns the original reference. The item index can be recreated at any time
with `socialvault reindex`; RAW files are never changed during rebuilding.

### Immutability guarantees

- Local immutable writes create a complete temporary file, fsync it, mark it
  read-only, and atomically link it into place without overwriting a target.
- S3 immutable writes use `If-None-Match: *`, so competing creates cannot both
  replace the same key.
- Both backends reject deletion of paths in the RAW namespace.
- `raw.json` is the commit marker and is written after the asset and metadata.
- The mutable index, checkpoints, and DLQ are stored outside RAW.

## Providers

| Name | Data | Credential model |
|---|---|---|
| `demo` | Five deterministic sample records | None |
| `github_stars` | Authenticated user's starred repositories + README assets | GitHub token |
| `reddit_saved` | Saved posts and comments | OAuth client + refresh token |
| `twitter` | Authenticated user's bookmarks | OAuth 2.0 user access token |
| `youtube` | Authenticated user's liked videos | OAuth client + refresh token |

Providers fetch newest-first. A successful cycle checkpoints the newest
external ID; the next cycle stops when it reaches that ID. Failed or partial
cycles do not advance the checkpoint, so retrying is safe.

Third-party plugins use the `socialvault.providers` entry-point group. See
[docs/provider-sdk.md](docs/provider-sdk.md).

## Development

```bash
make install
make check
```

`make check` runs Ruff, strict mypy, and the complete pytest suite. The suite
includes the offline ingestion pipeline, local and S3 immutability contracts,
Redis acknowledgement behavior, slow-worker draining, CLI quick start, MCP
tool behavior, and a real MCP stdio protocol round trip.

## Deployment boundaries

The MCP server currently supports stdio only. Run it directly from an MCP
client or attach the client to `docker compose run --rm -T mcp`. The repository
does not claim that stdio is an HTTP service.

The Kubernetes template deploys only the Redis-backed ingestion worker. It uses
one worker because the current per-user index is a JSON read-modify-write file;
horizontal writers could lose concurrent index updates. Replace the index with
a transactional database before scaling writers horizontally. Configure the
container image, S3 bucket, workload identity, and provider secrets before
applying the template.

More design detail is in [docs/architecture.md](docs/architecture.md), and MCP
usage is in [docs/mcp-server.md](docs/mcp-server.md).
