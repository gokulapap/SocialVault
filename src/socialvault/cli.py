"""SocialVault CLI.

  socialvault ingest    --provider demo --user gokul
  socialvault list      --user gokul [--provider demo] [--type link]
  socialvault search    --user gokul "kubernetes"
  socialvault get       --user gokul --id <item_id>
  socialvault stats     --user gokul
  socialvault providers list
  socialvault dlq       --user gokul
  socialvault mcp serve            # stdio MCP server
"""
from __future__ import annotations

import asyncio
import json

import typer

from .config import get_settings
from .core.models import ContentType
from .core.registry import list_providers
from .logging import configure_logging, get_logger
from .orchestration.memory_queue import MemoryQueue
from .orchestration.queue import Queue
from .orchestration.workers import (
    INGEST_QUEUE,
    IngestionWorker,
    drain_until_idle,
)
from .raw.index import RawIndex
from .raw.reader import RawReader
from .raw.writer import RawWriter
from .storage.factory import get_storage

app = typer.Typer(
    add_completion=False,
    help="SocialVault — centralized resource for everything you save online.",
    rich_markup_mode="rich",
)

providers_app = typer.Typer(help="Manage providers")
mcp_app = typer.Typer(help="Run the MCP server")
app.add_typer(providers_app, name="providers")
app.add_typer(mcp_app, name="mcp")


def _bootstrap() -> None:
    s = get_settings()
    configure_logging(s.log_level)


def _build_queue() -> Queue:
    s = get_settings()
    if s.queue_backend == "redis":
        from .orchestration.redis_queue import RedisQueue
        return RedisQueue(s.redis_url)
    return MemoryQueue()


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
        worker = IngestionWorker(queue, storage)
        await worker.kick(provider, user)
        log.info("cli.ingest.start", provider=provider, user=user)
        await drain_until_idle([worker], queue, qs=[INGEST_QUEUE])
        log.info("cli.ingest.done")

    asyncio.run(_run())


# --- list / search / get / stats ------------------------------------------


@app.command("list")
def list_items_cmd(
    user: str = typer.Option(..., "--user", "-u"),
    provider: str | None = typer.Option(None, "--provider"),
    type_: str | None = typer.Option(None, "--type"),
    limit: int = typer.Option(20, "--limit", "-n"),
    offset: int = typer.Option(0, "--offset"),
    json_out: bool = typer.Option(False, "--json"),
) -> None:
    """List saved items, newest first."""
    _bootstrap()
    storage = get_storage()
    ct = ContentType(type_) if type_ else None
    entries = RawIndex(storage).list(
        user, provider=provider, content_type=ct, limit=limit, offset=offset
    )
    if json_out:
        typer.echo(json.dumps([e.model_dump(mode="json") for e in entries], indent=2, default=str))
        return
    if not entries:
        typer.echo("(no items)")
        return
    for e in entries:
        title = e.title or e.external_id
        typer.echo(f"  [{e.content_type.value:8s}] {e.provider:14s} {e.fetched_at.date()}  {title}")
        if e.source_url:
            typer.echo(f"      {e.source_url}")
        typer.echo(f"      id={e.item_id}")


@app.command()
def search(
    query: str = typer.Argument(...),
    user: str = typer.Option(..., "--user", "-u"),
    limit: int = typer.Option(20, "--limit", "-n"),
    json_out: bool = typer.Option(False, "--json"),
) -> None:
    """Token-overlap search over the item index."""
    _bootstrap()
    storage = get_storage()
    entries = RawIndex(storage).search(user, query, limit=limit)
    if json_out:
        typer.echo(json.dumps([e.model_dump(mode="json") for e in entries], indent=2, default=str))
        return
    if not entries:
        typer.echo("no matches")
        return
    for e in entries:
        title = e.title or e.external_id
        typer.echo(f"  [{e.content_type.value}] {title}")
        if e.source_url:
            typer.echo(f"      {e.source_url}")
        typer.echo(f"      id={e.item_id}  provider={e.provider}")


@app.command()
def get(
    user: str = typer.Option(..., "--user", "-u"),
    id_: str = typer.Option(..., "--id"),
    payload: bool = typer.Option(True, "--payload/--no-payload", help="Include the raw provider payload"),
) -> None:
    """Print one item's metadata + optional payload as JSON."""
    _bootstrap()
    storage = get_storage()
    entry = RawIndex(storage).get(user, id_)
    if entry is None:
        typer.echo(json.dumps({"error": "not_found", "id": id_}))
        raise typer.Exit(1)
    out: dict = {"item": entry.model_dump(mode="json")}
    if payload:
        reader = RawReader(storage)
        from .core.models import RawRef
        ref = RawRef(
            user_id=entry.user_id,
            provider=entry.provider,
            content_type=entry.content_type,
            raw_id=entry.raw_id,
            path=entry.raw_path,
        )
        try:
            out["payload"] = reader.read_payload(ref)
        except Exception as e:  # noqa: BLE001
            out["payload_error"] = str(e)
    typer.echo(json.dumps(out, indent=2, default=str))


@app.command()
def stats(
    user: str = typer.Option(..., "--user", "-u"),
    json_out: bool = typer.Option(False, "--json"),
) -> None:
    """Compact summary of items per provider / content type."""
    _bootstrap()
    storage = get_storage()
    s = RawIndex(storage).stats(user)
    if json_out:
        typer.echo(json.dumps(s, indent=2))
        return
    typer.echo(f"user={user}  total={s['total']}")
    typer.echo("by provider:")
    for k, v in sorted(s["by_provider"].items(), key=lambda kv: -kv[1]):
        typer.echo(f"  {k:14s} {v}")
    typer.echo("by content type:")
    for k, v in sorted(s["by_content_type"].items(), key=lambda kv: -kv[1]):
        typer.echo(f"  {k:14s} {v}")


# --- providers / dlq / mcp ------------------------------------------------


@providers_app.command("list")
def providers_list() -> None:
    """Show every provider plugin currently registered."""
    for name, cls in sorted(list_providers().items()):
        typer.echo(f"  {name:18s}  {cls.__module__}.{cls.__name__}")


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


@mcp_app.command("serve")
def mcp_serve() -> None:
    """Run the MCP server over stdio. Wire this into your MCP client's
    `mcpServers` config to expose the vault as MCP tools."""
    _bootstrap()
    from .mcp.server import run_stdio
    asyncio.run(run_stdio())


_ = RawWriter  # keep RawWriter import used (helps import-cycle detection)


if __name__ == "__main__":
    app()
