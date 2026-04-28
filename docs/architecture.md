# Architecture

## Two layers, one direction

The single most important rule in SocialVault is that data flows in one
direction:

```
Provider plugin  →  RAW layer  →  Processing engine  →  Processed layer
                    (immutable)        (versioned)
```

There is no path that lets a processor mutate RAW. There is no path that
lets a provider create a `ProcessedItem`. These constraints are encoded in
the type system (`ProviderItem` cannot reach `ProcessedWriter`; `RawWriter`
is the only sink that accepts a `ProviderItem`) and in the file system
(RAW files are written `O_EXCL` + `chmod 444`, and the local backend
refuses to delete read-only paths).

This decoupling is what enables every interesting capability:

- **Reprocessing**: any processor can be upgraded and re-run against RAW.
- **New content types**: ship a Processor subclass; nothing else changes.
- **New providers**: ship a ProviderPlugin subclass; nothing else changes.
- **Audit + replay**: every processed record points at its RAW source.

## Why pydantic models for the boundary

Pydantic gives us three things at the cost of one dependency:

1. *Validation* at the boundary — providers cannot smuggle malformed data
   into RAW.
2. *JSON-by-default* serialization, which the storage backends rely on.
3. A *single source of truth* for the schema; `ProcessedItem` is what the
   API returns, what the index stores, what the CLI prints.

## Why the RAW layer is a directory per record

```
vault/{user}/raw/{provider}/{type}/YYYY/MM/DD/{raw_id}/
    raw.json
    metadata.json
    original_file
```

- *Hash-keyed paths*: re-ingesting the same content is a no-op.
- *One file per concern*: we can rotate metadata format independently.
- *Bucket date in the path*: time-range scans are O(prefix), not O(N).
- *Asset stays as bytes*: no double encoding, no risk of corruption.

## Reprocessing

When you upgrade a processor's `version`, the engine produces a new
`ProcessedItem` with the same `id` (because `id = hash(raw_ref)`, not
`hash(raw_ref + version)`). `ProcessedWriter` sees the version mismatch
and moves the old markdown to:

```
processed/_archive/{old_processor_version}/...
```

This means you can always diff `v1` against `v2` of the parser before
deciding to clean up.

## Plugin discovery

Two registration paths:

1. *In-tree*: decorate with `@register_provider("name")`. Used by the
   built-in plugins so tests don't depend on the package being installed
   via pip.
2. *Out-of-tree*: declare an `entry_point` under `socialvault.providers`
   in your wheel's `pyproject.toml`. Install the wheel, restart the
   workers, and `socialvault providers list` picks it up. This is the
   "plugin marketplace" pathway in the README.

## Orchestration

Two queues, two worker pools, one shared abstraction:

```
provider plugins  ──►  ingest queue  ──►  IngestionWorker  ──►  RAW
                                                                │
                                                                ▼
                                          ProcessingWorker  ◄── process queue
                                                  │
                                                  ▼
                                          ProcessedWriter
```

The two pools have different scaling profiles and rate-limit pressures —
they must be scaled independently. Ingestion latency is dominated by
provider RPS; processing latency is dominated by OCR / LLM / embedding
calls. KEDA queue-depth HPAs are configured for both.

## Idempotency keys

Every processing job carries `(user_id, raw_ref, content_type)`. Workers
can be killed and rescheduled without producing duplicate processed
records, because:

- `RawWriter.write` returns `created=False` on hash collision (already
  ingested).
- `Processor.make_id(ref) = hash(user_id, provider, content_type, raw_id)`
  is deterministic.
- `ProcessedWriter.write` upserts on `id`.

## Failure modes & DLQ

If a job's `max_attempts` is exhausted, the worker writes the job + the
last error into `vault/{user}/index/dlq.jsonl` and moves on.
`socialvault dlq --user X --tail 50` peeks the DLQ.
