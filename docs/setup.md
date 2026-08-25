# SocialVault setup guide

This guide starts with a credential-free local smoke test, then adds only the
provider or deployment pieces you need.

## 1. Prerequisites

You need:

- Git.
- Python 3.11 (`python3.11 --version` must succeed).
- About 500 MB of free space for a development environment.
- Docker Desktop only if you want Redis/containers.

Do not put tokens in shell history, MCP JSON committed to a repository, or a
tracked `.env` file. SocialVault ignores `.env`, `.venv`, and `.vault` by
default.

## 2. Install in an isolated environment

From the repository root:

```bash
python3.11 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install -e ".[dev]"
cp .env.example .env
```

On Windows PowerShell, activate with:

```powershell
.venv\Scripts\Activate.ps1
```

If you need Redis or S3, install their optional dependencies too:

```bash
python -m pip install -e ".[dev,redis,s3]"
```

## 3. Run the no-credential smoke test

```bash
socialvault doctor
socialvault providers list
socialvault ingest --provider demo --user my-vault
socialvault list --user my-vault
socialvault search --user my-vault kubernetes
socialvault stats --user my-vault
socialvault verify --user my-vault
```

Expected result: `doctor` reports healthy checks, ingestion exits with status
0, stats reports five demo items, and verification reports no findings.

Run the full project verification at any time:

```bash
make check
```

## 4. Choose where data lives

### Local filesystem (default)

Edit `.env`:

```dotenv
STORAGE_BACKEND=local
VAULT_ROOT=./.vault
QUEUE_BACKEND=memory
```

Use an absolute `VAULT_ROOT` when the MCP server is started by a desktop app.
Relative paths are resolved from the process working directory, which may not
be the repository root.

### Amazon S3 or an S3-compatible service

Install the S3 extra and configure:

```dotenv
STORAGE_BACKEND=s3
S3_BUCKET=my-socialvault-bucket
S3_REGION=us-east-1
# S3_ENDPOINT=http://localhost:9000  # only for MinIO/another compatible service
```

Use the standard AWS credential chain: workload identity/instance role is
preferred in production; an AWS profile or environment variables can be used
locally. The bucket must already exist. Immutable creates use the standard
`If-None-Match: *` precondition; confirm that a non-AWS compatible service
supports conditional `PutObject` requests.

## 5. Configure a real provider

Only configure providers you use. An empty credential leaves the provider
installed but ingestion returns a clear error and a non-zero exit code.

### GitHub stars

Create a GitHub access token able to read the authenticated user's starred
repositories, then set:

```dotenv
GITHUB_TOKEN=github_pat_...
```

Test it:

```bash
socialvault ingest --provider github_stars --user my-vault
socialvault list --user my-vault --provider github_stars
```

### Reddit saved items

Create a Reddit OAuth application and a refresh token with read access, then
set:

```dotenv
REDDIT_CLIENT_ID=...
REDDIT_CLIENT_SECRET=...
REDDIT_REFRESH_TOKEN=...
```

Test with `--provider reddit_saved`.

### X/Twitter bookmarks

The bookmarks endpoint requires an OAuth 2.0 *user access token*. An
application-only bearer token is not enough. Obtain the scopes required by the
current X API for reading the user and bookmarks, then set:

```dotenv
TWITTER_BEARER_TOKEN=...
```

If the user token expires, replace it in `.env`; SocialVault never stores the
token in the vault. Test with `--provider twitter`.

### YouTube liked videos

YouTube private account data requires OAuth 2.0. Create a Google OAuth client,
authorize the `https://www.googleapis.com/auth/youtube.readonly` scope, and
obtain an offline refresh token. Set:

```dotenv
YOUTUBE_CLIENT_ID=...
YOUTUBE_CLIENT_SECRET=...
YOUTUBE_REFRESH_TOKEN=...
```

SocialVault exchanges the refresh token at runtime, resolves the authenticated
channel's likes playlist, and reads its items. It does not support Watch Later,
which the YouTube Data API does not expose through `playlistItems.list`.

Test with `--provider youtube`.

### Why Pocket is absent

Pocket services and the API shut down in July 2025, so a live Pocket provider
would always fail. Old Pocket export data can still be preserved by writing a
small import plugin using the provider SDK; do not enter obsolete Pocket API
credentials.

## 6. Connect an MCP client

First find absolute paths:

```bash
pwd
python -c "import shutil; print(shutil.which('socialvault-mcp'))"
```

Add the following to the client's MCP configuration, replacing both paths:

```json
{
  "mcpServers": {
    "socialvault": {
      "command": "/absolute/repo/.venv/bin/socialvault-mcp",
      "env": {
        "VAULT_ROOT": "/absolute/repo/.vault",
        "STORAGE_BACKEND": "local",
        "QUEUE_BACKEND": "memory",
        "LOG_FORMAT": "json"
      }
    }
  }
}
```

Restart the client and call `list_providers` or `vault_stats`. SocialVault logs
only to stderr; stdout is reserved for MCP JSON-RPC frames.

## 7. Durable Redis worker mode

Start Redis:

```bash
docker compose up -d redis
```

Set:

```dotenv
QUEUE_BACKEND=redis
REDIS_URL=redis://localhost:6379/0
```

Run one long-lived writer in terminal 1:

```bash
socialvault worker
```

Queue cycles from terminal 2:

```bash
socialvault enqueue --provider demo --user my-vault
```

The worker moves jobs through a Redis inflight list and acknowledges the exact
reserved payload. On single-worker startup it returns abandoned inflight jobs
to the queue. Do not start multiple writers against the same JSON index.

## 8. Docker workflow

Build and start Redis:

```bash
docker compose build
docker compose up -d redis
docker compose run --rm demo
```

The demo and MCP services share the `vault-data` named volume. To attach an MCP
client to the containerized stdio server, configure the client command as
`docker` with arguments similar to:

```json
{
  "command": "docker",
  "args": [
    "compose", "-f", "/absolute/repo/docker-compose.yml",
    "run", "--rm", "-T", "mcp"
  ]
}
```

`docker compose down` preserves the named vault volume. Do not add `-v` unless
you intentionally want Docker to delete that data.

## 9. Repair and troubleshooting

### Rebuild a missing index

```bash
socialvault reindex --user my-vault
```

This reads committed immutable metadata and recreates only
`index/items.json`. It does not modify RAW records.

### Inspect permanent failures

```bash
socialvault dlq --user my-vault --tail 50
```

Common causes are missing/expired credentials, provider rate limits, an asset
larger than `INGEST_MAX_ASSET_BYTES`, and an unreachable storage backend.

### A command is not found

Activate `.venv`, or call `.venv/bin/socialvault` directly. Confirm the editable
install with:

```bash
python -m pip show socialvault
```

### MCP starts but the client sees no tools

- Use an absolute executable path.
- Use an absolute `VAULT_ROOT`.
- Set `LOG_FORMAT=json` in the MCP environment.
- Run the same executable manually; it should wait silently for protocol input
  while logging a startup record to stderr.
- Run `.venv/bin/python -m pytest tests/mcp/test_mcp_stdio.py -q`.

### Reset configuration without deleting data

Rename `.env` and copy `.env.example` again. Never delete `.vault` as a routine
troubleshooting step; it contains the immutable source records.
