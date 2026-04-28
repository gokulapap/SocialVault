"""SocialVault CLI.

  socialvault ingest    --provider demo --user gokul
  socialvault process   --user gokul                 # drain processing queue once
  socialvault reprocess --user gokul --type pdf
  socialvault search    --user gokul "kubernetes security"
  socialvault providers list
  socialvault status    --user gokul
"""
from __future__ import annotations

import asyncio
import json
from datetime import datetime
from pathlib import Path
from typing import Optional

import typer

from .config import get_settings
from .core.models import ContentType
from .core.registry import list_processors, list_providers
from .dedupe.hash_dedupe import HashDedupe
from .dedupe.semantic_dedupe import SemanticDedupe
from .enrichment.ai_client import get_llm_client
from .enrichment.embeddings import get_embedder
from .logging import configure_logging, get_logger
from .orchestration.memory_queue import MemoryQueue
from .orchestration.queue import Queue
from .orchestration.workers import (
    INGEST_QUEUE,
    PROCESS_QUEUE,
    IngestionWorker,
    ProcessingWorker,
    drain_until_idle,
)
from .processing.engine import ProcessingEngine
from .search.search import search as do_search
from .storage.factory import get_storage

app = typer.Typer(
    add_completion=False,
    help="SocialVault — universal knowledge ingestion + transformation.",
    rich_markup_mode="rich",
)

providers_app = typer.Typer(help="Manage providers")
processors_app = typer.Typer(help="Manage processors")
app.add_typer(providers_app, name="providers")
app.add_typer(processors_app, name="processors")


def _bootstrap() -> None:
    s = get_settings()
    configure_logging(s.log_level)


def _build_queue() -> Queue:
    s = get_settings()
    if s.queue_backend == "redis":
        from .orchestration.redis_queue import RedisQueue
        return RedisQueue(s.redis_url)
    return MemoryQueue()


def _build_engine(storage):
    s = get_settings()
    return ProcessingEngine(
        storage,
        enrichment=get_llm_client(s),
        embedder=get_embedder(s),
        hash_dedupe=HashDedupe(storage),
        semantic_dedupe=SemanticDedupe(storage),
    )


# --- ingest ----------------------------------------------------------------


@app.command()
def ingest(
    provider: str = typer.Option(..., "--provider", "-p", help="Provider name (e.g. demo, twitter)"),
    user: str = typer.Option(..., "--user", "-u", help="User id namespace"),
) -> None:
    """Run an ingestion cycle for one provider/user."""
    _bootstrap()
    log = get_logger("cli.ingest")
    storage = get_storage()
    queue = _build_queue()

    async def _run() -> None:
        ing = IngestionWorker(queue, storage)
        engine = _build_engine(storage)
        proc = ProcessingWorker(queue, engine)
        await ing.kick(provider, user)
        log.info("cli.ingest.start", provider=provider, user=user)
        await drain_until_idle([ing, proc], queue, qs=[INGEST_QUEUE, PROCESS_QUEUE])
        log.info("cli.ingest.done")

    asyncio.run(_run())


# --- process (drain only) --------------------------------------------------


@app.command()
def process(
    user: str = typer.Option(..., "--user", "-u"),
) -> None:
    """Drain the processing queue once (useful when running workers from a
    separate ingestion shell)."""
    _bootstrap()
    storage = get_storage()
    queue = _build_queue()

    async def _run() -> None:
        engine = _build_engine(storage)
        proc = ProcessingWorker(queue, engine)
        await drain_until_idle([proc], queue, qs=[PROCESS_QUEUE])

    asyncio.run(_run())
    typer.echo(f"processed user={user}")


# --- reprocess -------------------------------------------------------------


@app.command()
def reprocess(
    user: str = typer.Option(..., "--user", "-u"),
    type_: Optional[str] = typer.Option(None, "--type", help="Restrict to one content type"),
    provider: Optional[str] = typer.Option(None, "--provider"),
    since: Optional[str] = typer.Option(None, "--since", help="ISO date YYYY-MM-DD"),
) -> None:
    """Re-run processing on RAW. Never mutates RAW."""
    _bootstrap()
    storage = get_storage()
    engine = _build_engine(storage)

    ct = ContentType(type_) if type_ else None
    since_dt: datetime | None = None
    if since:
        since_dt = datetime.fromisoformat(since)

    async def _run() -> int:
        return await engine.reprocess(user, content_type=ct, provider=provider, since=since_dt)

    n = asyncio.run(_run())
    typer.echo(f"reprocessed {n} records")


# --- search ----------------------------------------------------------------


@app.command()
def search(
    query: str = typer.Argument(..., help="Search query"),
    user: str = typer.Option(..., "--user", "-u"),
    limit: int = typer.Option(10, "--limit", "-n"),
    json_out: bool = typer.Option(False, "--json", help="Emit machine-readable JSON"),
) -> None:
    """Search the knowledge base."""
    _bootstrap()
    storage = get_storage()
    embedder = get_embedder()

    async def _run() -> list[dict]:
        return await do_search(storage, user, query, limit=limit, embedder=embedder)

    results = asyncio.run(_run())
    if json_out:
        typer.echo(json.dumps(results, indent=2, default=str))
        return
    if not results:
        typer.echo("no matches")
        return
    for r in results:
        typer.echo(f"• [{r.get('category')}] {r.get('title')}")
        if r.get("summary"):
            typer.echo(f"    {r['summary'][:160]}")
        typer.echo(f"    {r.get('md_path')}")


# --- providers / processors discovery --------------------------------------


@providers_app.command("list")
def providers_list() -> None:
    """Show every provider plugin currently registered."""
    for name, cls in sorted(list_providers().items()):
        typer.echo(f"  {name:18s}  {cls.__module__}.{cls.__name__}")


@processors_app.command("list")
def processors_list() -> None:
    """Show every processor plugin currently registered."""
    for name, cls in sorted(list_processors().items()):
        typer.echo(f"  {name:18s}  {cls.__module__}.{cls.__name__}  (v{getattr(cls, 'version', '?')})")


# --- status ----------------------------------------------------------------


@app.command()
def status(
    user: str = typer.Option(..., "--user", "-u"),
) -> None:
    """Print a compact summary of the user's vault."""
    _bootstrap()
    storage = get_storage()
    from .processed.index import IndexStore
    idx = IndexStore(storage)
    by_cat: dict[str, int] = {}
    by_provider: dict[str, int] = {}
    n = 0
    for rec in idx.iter_records(user):
        by_cat[rec.get("category", "?")] = by_cat.get(rec.get("category", "?"), 0) + 1
        by_provider[rec.get("provider", "?")] = by_provider.get(rec.get("provider", "?"), 0) + 1
        n += 1
    typer.echo(f"user={user}  records={n}")
    typer.echo("by category:")
    for k, v in sorted(by_cat.items(), key=lambda kv: -kv[1]):
        typer.echo(f"  {k:14s} {v}")
    typer.echo("by provider:")
    for k, v in sorted(by_provider.items(), key=lambda kv: -kv[1]):
        typer.echo(f"  {k:14s} {v}")


# --- DLQ peek --------------------------------------------------------------


@app.command()
def dlq(
    user: str = typer.Option(..., "--user", "-u"),
    tail: int = typer.Option(20, "--tail", "-n"),
) -> None:
    """Show the last N entries from the dead-letter queue."""
    _bootstrap()
    storage = get_storage()
    from .storage.paths import PathBuilder
    try:
        text = storage.get(PathBuilder.dlq(user)).decode("utf-8")
    except Exception:  # noqa: BLE001
        typer.echo("(empty)")
        return
    lines = [ln for ln in text.splitlines() if ln.strip()]
    for ln in lines[-tail:]:
        typer.echo(ln)


_ = Path  # keep typer happy for path types in some envs


if __name__ == "__main__":
    app()
