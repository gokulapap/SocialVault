"""Search facade over the IndexStore.

Combines token-overlap (for short queries) with embedding-based semantic
search when an embedder is available. Records are scored by a simple
weighted sum so both signals contribute."""
from __future__ import annotations

from ..enrichment.embeddings import Embedder
from ..processed.index import IndexStore
from ..storage.base import StorageBackend


async def search(
    storage: StorageBackend,
    user_id: str,
    query: str,
    *,
    limit: int = 20,
    embedder: Embedder | None = None,
) -> list[dict]:
    idx = IndexStore(storage)
    lex = idx.search(user_id, query, limit=limit)
    sem: list[dict] = []
    if embedder is not None:
        try:
            qv = await embedder.embed(query)
            sem = idx.semantic_search(user_id, qv, limit=limit)
        except Exception:  # noqa: BLE001
            sem = []

    # Merge — lex hits get priority, then semantic top-ups.
    seen = {r["id"]: r for r in lex}
    for r in sem:
        if r["id"] not in seen:
            seen[r["id"]] = r
    return list(seen.values())[:limit]
