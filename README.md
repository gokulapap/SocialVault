# SocialVault

> Universal knowledge ingestion + transformation platform.
> Collects bookmarks/saves/stars from many providers, preserves the original
> bytes forever in a RAW layer, then transforms them into a clean, searchable,
> AI-enriched knowledge base.

---

## Why this exists

Every "save for later" lives in a different silo — Twitter bookmarks, GitHub
stars, Reddit saves, YouTube "Watch Later", Pocket, Notion — and every silo
has its own format, its own API quirks, and its own way of going dark
(rate-limit, deprecation, account loss). SocialVault solves three problems
at once:

1. **Capture** the content from every provider with a uniform plugin contract.
2. **Preserve** the original bytes in an immutable RAW layer so nothing is
   ever lost or destructively transformed.
3. **Transform** the content into a clean, normalized, embedded, searchable
   knowledge base — and let you re-run the transform any time the parsers,
   models, or taxonomies improve.

---

## Core invariant: dual-storage architecture

```
┌──────────────────────────────────────────────────────────────────┐
│                       RAW LAYER (immutable)                      │
│    /vault/{user}/raw/{provider}/{type}/YYYY/MM/DD/{id}/          │
│        ├── raw.json        ← provider response, unmodified       │
│        ├── metadata.json   ← envelope: hashes, fetched_at, etag  │
│        └── original_file   ← exact bytes of the asset            │
└──────────────────────────────────────────────────────────────────┘
                                │
                                │  (read-only)
                                ▼
┌──────────────────────────────────────────────────────────────────┐
│                  PROCESSING ENGINE (pluggable)                   │
│   PDF / Image / Link / Video / Text / Document processors,       │
│   versioned, idempotent, re-runnable against the RAW layer.      │
└──────────────────────────────────────────────────────────────────┘
                                │
                                ▼
┌──────────────────────────────────────────────────────────────────┐
│                   PROCESSED / KNOWLEDGE LAYER                    │
│    /vault/{user}/processed/{category}/{provider}/YYYY-MM-DD.md   │
│    /vault/{user}/index/                                          │
│        ├── index.json        ← unified searchable schema         │
│        └── embeddings.json   ← vectors for semantic search/dedupe│
└──────────────────────────────────────────────────────────────────┘
```

**Hard rules enforced in code (and by tests in `tests/storage/`):**

1. The RAW layer is *append-only*. The `RawWriter` opens files with `O_EXCL`
   and refuses to overwrite. `RawReader` is read-only by type.
2. Processors only consume `RawRef`s — they cannot mutate raw data. The
   contract is one-way.
3. Every processed record carries `raw_ref_path` + `processor_version`, so
   reprocessing produces a new processed record and never destroys history.

---

## Architecture

```mermaid
flowchart LR
    subgraph Providers["Provider plugins (ingestion only)"]
        P1[Twitter/X bookmarks]
        P2[GitHub stars]
        P3[Reddit saved]
        P4[YouTube liked]
        P5[Pocket]
        P6[Notion]
    end

    subgraph Q1[Ingestion queue]
        IQ((redis/kafka))
    end

    subgraph IngestionWorkers[Ingestion workers]
        IW1[fetch + dedupe]
        IW2[asset download]
    end

    subgraph RAW["RAW layer (immutable)"]
        R[(local/S3)]
    end

    subgraph Q2[Processing queue]
        PQ((redis/kafka))
    end

    subgraph Engine[Processing engine]
        DISP{type dispatcher}
        PDF[PDFProcessor]
        IMG[ImageProcessor<br/>OCR + caption]
        LNK[LinkProcessor<br/>readability]
        VID[VideoProcessor<br/>transcript]
        TXT[TextProcessor]
        DOC[DocumentProcessor]
    end

    subgraph Enrich[AI enrichment]
        CAT[categorize]
        TAG[tag]
        SUM[summarize]
        EMB[embed]
    end

    subgraph Dedupe[Deduplication]
        H[hash dedupe]
        S[semantic dedupe]
    end

    subgraph Processed["Processed / knowledge layer"]
        MD[markdown]
        IDX[index.json]
        EMBJ[embeddings.json]
        GH[GitHub publisher]
    end

    Providers --> IQ --> IngestionWorkers --> RAW
    RAW --> PQ --> DISP
    DISP --> PDF & IMG & LNK & VID & TXT & DOC
    PDF & IMG & LNK & VID & TXT & DOC --> Enrich
    Enrich --> Dedupe
    Dedupe --> Processed
```

---

## Repo layout

```
src/socialvault/
  core/         domain models, IDs, hashing, plugin registry
  storage/      backend abstraction (local FS, S3); path conventions
  raw/          RawWriter (immutable), RawReader
  processed/    markdown writer, index writer, GitHub publisher
  providers/    ProviderPlugin SDK + reference plugins
  processing/   Processor SDK + reference processors (pdf/image/link/video/text/document)
  enrichment/   LLM client, categorizer, tagger, summarizer, embeddings
  dedupe/       hash + semantic dedupe
  orchestration/queue abstraction, workers, retry, DLQ
  api/          FastAPI surface (optional)
  search/       search + reprocess commands
  cli.py        Typer CLI entrypoint
tests/          contract, processing, storage, e2e, load
deploy/k8s/     Kustomize manifests for ingestion + processing workers
docs/           architecture, provider-sdk, processing-engine
examples/       sample raw + processed snapshots
```

---

## Quickstart (local)

```bash
# 1. Install
pip install -e ".[dev]"

# 2. Configure
cp .env.example .env
# edit VAULT_ROOT, OPENAI_API_KEY, etc.

# 3. Boot dependencies
docker compose up -d redis minio

# 4. Run an ingestion (example: GitHub stars; no creds → demo plugin)
socialvault ingest --provider demo --user gokul

# 5. Process the RAW data
socialvault process --user gokul

# 6. Search
socialvault search --user gokul "kubernetes security"

# 7. Reprocess everything (e.g. after upgrading the PDF parser)
socialvault reprocess --user gokul --type pdf
```

---

## Provider plugin SDK (10-line example)

```python
from socialvault.providers import ProviderPlugin, ProviderItem, register

@register("github_stars")
class GitHubStarsProvider(ProviderPlugin):
    name = "github_stars"

    async def authenticate(self):
        return AuthContext(token=os.environ["GITHUB_TOKEN"])

    async def fetch_items(self, since):
        async for repo in self._paginate("/user/starred", since=since.cursor):
            yield ProviderItem(
                external_id=str(repo["id"]),
                content_type="link",
                payload=repo,
                asset_url=None,
            )
```

A plugin **only** ingests. It never parses, summarizes, or categorizes — that
is exclusively the processing engine's job. This decoupling is enforced by
the type system: `ProviderPlugin` returns `ProviderItem`, and the only sink
that accepts a `ProviderItem` is `RawWriter`.

See `docs/provider-sdk.md` for the full contract.

---

## Processing engine

Processors are registered against a `content_type` and a `version`. The
engine dispatches each `RawRef` to the correct processor, runs enrichment,
runs dedupe, and writes the processed record.

To add a new content type — say, podcast episodes — you write one
`Processor` subclass and register it. Nothing else changes.

See `docs/processing-engine.md`.

---

## Reprocessing

```bash
# Reprocess only PDFs, only those ingested after a date
socialvault reprocess --user gokul --type pdf --since 2026-01-01

# Reprocess everything from a single provider
socialvault reprocess --user gokul --provider twitter

# Reprocess against a specific processor version (e.g. roll back)
socialvault reprocess --user gokul --type image --processor-version 1.4.0
```

Reprocessing **never mutates RAW**. It produces new processed records
tagged with the new processor version. Old records are kept in
`processed/_archive/` so you can diff before/after.

---

## Scaling

* Ingestion and processing are independent worker pools — scale them on
  different signals (provider rate-limit headroom vs. CPU/GPU pressure).
* Heavy processors (Whisper transcript, vision LLMs, OCR on big PDFs) run
  on the `processing-cpu` or `processing-gpu` node pool, with their own
  queue lane so they do not starve fast text processors.
* Idempotency keys: `(user_id, raw_ref_path, processor_version)` — workers
  can be killed and rescheduled at any time without producing duplicates.

`deploy/k8s/` ships Kustomize manifests with HPA on queue depth.

---

## Security

* Per-user secrets stored via `SecretBackend` (env / SOPS / Vault / KMS).
* Signed URLs for media access through the API.
* RAW + processed paths are namespaced by `user_id`; the storage layer
  refuses cross-user reads.
* All ingested content goes through `validate_payload` before hitting the
  RAW writer (size cap, content-type sniff, magic-byte check).

---

## What's in this repo vs. what's stubbed

| Area | Status |
|---|---|
| Domain models, RAW/processed boundary, plugin registry | **Implemented** |
| Local + S3 storage backends | **Implemented** (S3 via boto3) |
| Provider SDK + demo + GitHub stars + Twitter bookmarks | **Implemented** |
| Processing engine + dispatcher + 6 processors | **Implemented** |
| Enrichment (LLM + embeddings) | **Pluggable client** — defaults to OpenAI; an offline `RuleBasedClient` is included so the pipeline runs end-to-end with no external API |
| Dedupe (hash + semantic) | **Implemented** |
| Queue abstraction (memory, redis) | **Implemented** |
| CLI + reprocess | **Implemented** |
| K8s manifests + Dockerfile | **Implemented** |
| FastAPI surface | **Implemented** (read-only search + media URL signer) |
| Tests: contract, RAW immutability, processing, e2e | **Implemented** |
| Load test | **Implemented** (locustfile) |

Everything that is real is real, and every external integration has a
working offline fallback so the pipeline can be exercised end-to-end on a
laptop in under 60 seconds.
