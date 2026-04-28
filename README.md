# SocialVault

> A centralized resource for everything you save online — exposed via MCP.

SocialVault collects bookmarks/saves/stars/likes from many providers
(Twitter, GitHub, Reddit, YouTube, Pocket, …), persists every item in an
immutable centralized RAW layer, and exposes the whole vault as an
[**MCP server**](https://modelcontextprotocol.io) so any MCP-compatible
client (Cursor, Continue, and any LLM desktop app that speaks MCP) can
browse and read the lot.

There is **no parsing**, **no AI summarization**, and **no knowledge
graph**. The product is the central store + MCP surface. If higher-level
processing is wanted later, it must run downstream of RAW and never
mutate it.

---

## Why this exists

Every "save for later" lives in a different silo with its own format and
its own way of going dark (rate-limit, deprecation, account loss).
SocialVault solves three problems:

1. **Capture** — uniform plugin contract across every provider.
2. **Preserve** — original bytes in an append-only RAW layer.
3. **Expose** — one MCP server lets your AI tools read it all.

---

## Architecture

```
┌──────────────────────────────────────────────────────────────────┐
│   Provider plugins                                               │
│   (twitter, github_stars, reddit_saved, youtube, pocket, …)      │
└───────────────────────────────┬──────────────────────────────────┘
                                │ ProviderItem
                                ▼
                       ┌────────────────────┐
                       │  Ingestion queue   │   memory | redis
                       └─────────┬──────────┘
                                 │
                                 ▼
                       ┌────────────────────┐
                       │  IngestionWorker   │
                       └─────────┬──────────┘
                                 │ RawWriter (immutable)
                                 ▼
┌──────────────────────────────────────────────────────────────────┐
│                 RAW layer  (centralized resource)                │
│   /vault/{user}/raw/{provider}/{type}/YYYY/MM/DD/{raw_id}/       │
│       raw.json        — provider response, unmodified            │
│       metadata.json   — envelope: hashes, timestamps, etag       │
│       <asset>         — original PDF / image / README / …        │
│   /vault/{user}/index/items.json   — searchable item index       │
└─────────────────────────┬────────────────────────────────────────┘
                          │
                          ▼
                ┌──────────────────────┐
                │     MCP server       │   stdio, ready for any
                │  (socialvault-mcp)   │   MCP-compatible client
                └──────────────────────┘
```

**Hard rules enforced in code (and by tests in `tests/storage/`):**

* The RAW layer is *append-only*. The local backend writes with
  `O_EXCL | O_CREAT | O_WRONLY` and chmods files to `444`. The S3 backend
  uses Object Lock (COMPLIANCE).
* `RawReader` is read-only by type. There is no "update" path into RAW.
* Re-ingesting the same content is a no-op — the path is keyed on the
  payload's content hash, so two providers saving the same article
  collapse into one record.
* Every item in the index points back at its RAW directory; the MCP
  server uses that to stream `raw.json` and signed-URL the asset.

---

## Quickstart (local, 60 seconds)

```bash
# 1. Install
pip install -e ".[redis,s3]"

# 2. Configure
cp .env.example .env

# 3. Ingest the demo provider (no creds needed — emits 5 sample items)
socialvault ingest --provider demo --user gokul

# 4. List what you have
socialvault list  --user gokul
socialvault stats --user gokul
socialvault search --user gokul "kubernetes"
```

To bring in a real provider, set the relevant token in `.env` and:

```bash
socialvault ingest --provider github_stars --user gokul
socialvault ingest --provider twitter      --user gokul
socialvault ingest --provider pocket       --user gokul
```

---

## Using SocialVault as an MCP server

The MCP server is the headline feature. Once installed, run:

```bash
socialvault-mcp           # stdio JSON-RPC; exits when client disconnects
```

Wire it into your MCP-compatible client. Most clients use the standard
`mcpServers` block — drop this into the client's config file:

```json
{
  "mcpServers": {
    "socialvault": {
      "command": "socialvault-mcp",
      "env": {
        "VAULT_ROOT": "/Users/<you>/.socialvault",
        "GITHUB_TOKEN": "ghp_…",
        "TWITTER_BEARER_TOKEN": "AAAA…"
      }
    }
  }
}
```

Restart the client; the SocialVault tools (`list_items`, `search_items`,
`get_item`, …) become available wherever your client surfaces tools.

### Tools the server exposes

| Tool             | What it does |
|------------------|--------------|
| `list_providers` | All registered provider plugins. |
| `list_items`     | Paginated item listing, filterable by provider / content type. |
| `search_items`   | Token-overlap search over the index. |
| `get_item`       | Full provider payload + metadata for one item. |
| `get_asset_url`  | Signed URL for the item's binary asset (PDF / image / README). |
| `vault_stats`    | Counts by provider and content type. |
| `ingest_now`     | Run a synchronous ingestion cycle. |

### Resource templates

* `socialvault://{user}/items` — directory listing.
* `socialvault://{user}/items/{item_id}` — one item as JSON.

---

## Repo layout

```
src/socialvault/
  core/         domain models, IDs, hashing, plugin registry
  storage/      backend abstraction (local FS, S3); path conventions
  raw/          RawWriter (immutable), RawReader, RawIndex
  providers/    ProviderPlugin SDK + reference plugins
  orchestration/queue abstraction, IngestionWorker, retry, DLQ
  mcp/          MCP server (stdio); the public surface of the vault
  cli.py        Typer CLI entrypoint
  config.py     pydantic-settings; single source for env reads
  logging.py    structured logging — pinned to stderr (MCP owns stdout)
tests/
  contract/     provider contract tests
  storage/      RAW immutability invariants
  e2e/          ingest pipeline end-to-end (no network)
  mcp/          MCP tool tests
deploy/k8s/     Kustomize manifests for ingestion-worker, redis, MCP svc
docs/           architecture + provider SDK
examples/       sample RAW snapshot
```

---

## Provider plugin SDK (full example)

```python
from socialvault.providers import ProviderPlugin, register_provider
from socialvault.core.models import (
    AuthContext, Checkpoint, ContentType, ProviderItem,
)

@register_provider("hackernews_upvotes")
class HackerNewsProvider(ProviderPlugin):
    name = "hackernews_upvotes"

    async def authenticate(self):
        return AuthContext(provider=self.name)

    async def fetch_items(self, since):
        async for story in self._paginate(since.cursor):
            yield ProviderItem(
                external_id=str(story["id"]),
                provider=self.name,
                user_id=self.user_id,
                content_type=ContentType.LINK,
                payload=story,                       # goes straight to RAW
                title=story.get("title"),            # used by MCP index
                source_url=story.get("url"),
            )
```

A plugin **only** ingests. It never parses, summarizes, or categorizes.
That decoupling is what lets us add a parsing/knowledge layer downstream
of RAW later without breaking anything.

See `docs/provider-sdk.md` for the full contract.

---

## Production deploy

Ingestion runs in K8s with a single deployment + KEDA-driven HPA on the
Redis queue depth. The MCP server runs as a separate pod when you want
remote MCP (the SDK supports SSE) or as a sidecar to a desktop client.

```bash
kustomize build deploy/k8s | kubectl apply -f -
```

Manifests cover:

* `ingestion-worker` deployment + KEDA `ScaledObject` on `sv:q:ingest`
* `redis` deployment + service
* `mcp-server` deployment + service (SSE transport)
* `socialvault-config` ConfigMap, `socialvault-secrets` Secret
* `NetworkPolicy` default-deny

---

## What's in the repo vs. what's stubbed

| Area | Status |
|---|---|
| Domain models, RAW immutability, plugin registry | **Implemented** |
| Local + S3 storage backends | **Implemented** (S3 via boto3, optional) |
| Provider SDK + demo + 5 reference plugins | **Implemented** |
| RawIndex + lightweight search | **Implemented** |
| Queue abstraction (memory, redis) + IngestionWorker | **Implemented** |
| MCP server (stdio) — 7 tools, 2 resource templates | **Implemented & verified end-to-end against the official MCP client** |
| CLI: ingest / list / get / search / stats / dlq / mcp serve | **Implemented** |
| Tests: contract, RAW immutability, ingest e2e, MCP tools | **Implemented** |
| K8s manifests, Dockerfile, docker-compose | **Implemented** |

Everything that is real is real, and the demo provider lets you take the
whole pipeline for a spin in under a minute with no credentials.

---

## Future work (deliberately out of scope for v0.2)

* Parsing / processing layer (PDF text extraction, OCR, transcript fetch)
  — would live in `src/socialvault/processing/` and consume RawRefs.
* AI enrichment (categorize / tag / summarize) and embeddings.
* Hash + semantic dedupe beyond the RAW-payload hash that already runs.
* Web UI on top of the MCP server.

These are easy to layer in later precisely because RAW is immutable and
the boundary is sharp.
