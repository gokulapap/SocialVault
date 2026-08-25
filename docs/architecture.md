# Architecture

SocialVault is intentionally narrow: providers ingest into a centralized
immutable RAW layer, an MCP server reads that layer. Nothing else.

## One-way data flow

```
Provider plugin  →  RAW layer (immutable)  →  MCP server (read-only)
```

MCP read tools have no update/delete path into RAW. The explicit `ingest_now`
tool may start the same ingestion worker used by the CLI. Providers produce
only `ProviderItem` values, `RawWriter` is the only RAW sink, and `RawReader`
exposes only reads. Local writes atomically link a complete read-only file;
S3 uses conditional creation. Both backends reject RAW deletion.

## Why pydantic models for the boundary

Pydantic gives us three things at the cost of one dependency:

1. *Validation* at the boundary — providers cannot smuggle malformed
   data into RAW.
2. *JSON-by-default* serialization, used by the storage backends.
3. A *single source of truth* for the schema; `IndexEntry` is what the
   MCP server returns, the CLI prints, and the index stores.

## Layout

```
vault/{user}/raw/{provider}/{type}/YYYY/MM/DD/{raw_id}/
    raw.json         — the original provider payload, canonically serialized
    metadata.json    — RawRecord envelope (timestamps, hashes, asset info)
    <asset>          — the binary attachment when there is one

vault/{user}/index/items.json        — RawIndex (item listing for MCP)
vault/{user}/index/checkpoints.json  — per-provider cursors
vault/{user}/index/dlq.jsonl         — dead-letter queue
```

Hash-keyed records plus the index give us re-ingest-as-no-op even when the
same payload is fetched on a later day. Bucket date in the path makes
time-range scans O(prefix). The index is a small JSON
document — fine up to ~100K items per user; beyond that, swap the
`RawIndex` implementation for SQLite/DuckDB without changing its
public methods.

## Plugin discovery

Two registration paths:

1. *In-tree*: `@register_provider("name")` (decorator). Used by the
   built-in plugins so tests don't depend on the package being installed
   via pip.
2. *Out-of-tree*: declare an `entry_point` under `socialvault.providers`
   in your wheel's `pyproject.toml`. Install the wheel, restart workers,
   and the plugin shows up in `socialvault providers list` and the MCP
   `list_providers` tool. This is the marketplace pathway.

## Why MCP is the only read surface

We deliberately *don't* ship a REST API in this version. Reasons:

* The interesting consumers (Cursor, Continue, and other LLM-driven
  desktop tooling) speak MCP natively.
* MCP is request-driven; we get list/get/search verbs without inventing
  our own URL grammar.
* The MCP SDK handles stdio transport and content-block framing. The process
  inherits the local user's access; remote transport/auth are not implemented.

If a non-AI consumer needs HTTP, add a separately authenticated remote
transport rather than exposing the local stdio process through a Service.

## Idempotency

Every ingestion job carries `(user_id, provider)`. Workers can be killed
and rescheduled at any time without producing duplicates because:

* `RawWriter.write` returns `created=False` on hash collision.
* The RawIndex `item_id = hash(user, provider, content_type, raw_id)`
  is deterministic, so re-ingest only updates the same row.
* Provider checkpoints store the newest external id only after the complete
  cycle succeeds. Partial cycles retry from the prior checkpoint.

## Failure modes & DLQ

If a job's `max_attempts` is exhausted, the worker writes the job + the
last error into `vault/{user}/index/dlq.jsonl` and removes it from inflight.
Inspect with
`socialvault dlq --user X --tail 50`.

## Logging

`structlog`, **pinned to stderr**. This is non-negotiable for the MCP
server: MCP multiplexes JSON-RPC frames over stdout, so any stray bytes
there corrupt the stream and the client disconnects. `configure_logging`
sets `logger_factory=structlog.PrintLoggerFactory(file=sys.stderr)` to
guarantee that.
