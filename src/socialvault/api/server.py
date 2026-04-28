"""Read-only API:

  GET /healthz
  GET /users/{user}/items?q=...&limit=20
  GET /users/{user}/items/{id}
  GET /users/{user}/items/{id}/raw   -> 302 to a signed URL
"""
from __future__ import annotations

from fastapi import FastAPI, HTTPException
from fastapi.responses import JSONResponse, RedirectResponse

from ..config import get_settings
from ..enrichment.embeddings import get_embedder
from ..processed.index import IndexStore
from ..search.search import search as do_search
from ..storage.factory import get_storage

app = FastAPI(title="SocialVault", version="0.1.0")


@app.get("/healthz")
async def healthz() -> dict:
    return {"ok": True}


@app.get("/users/{user}/items")
async def list_items(user: str, q: str | None = None, limit: int = 20) -> JSONResponse:
    storage = get_storage()
    if q:
        embedder = get_embedder()
        results = await do_search(storage, user, q, limit=limit, embedder=embedder)
    else:
        idx = IndexStore(storage)
        results = list(idx.iter_records(user))[:limit]
    return JSONResponse(results)


@app.get("/users/{user}/items/{item_id}")
async def get_item(user: str, item_id: str) -> JSONResponse:
    storage = get_storage()
    rec = IndexStore(storage).get(user, item_id)
    if rec is None:
        raise HTTPException(404, "not found")
    return JSONResponse(rec)


@app.get("/users/{user}/items/{item_id}/raw")
async def get_raw_link(user: str, item_id: str) -> RedirectResponse:
    storage = get_storage()
    rec = IndexStore(storage).get(user, item_id)
    if rec is None:
        raise HTTPException(404, "not found")
    raw_dir = rec.get("raw_ref_path")
    if not raw_dir:
        raise HTTPException(404, "no raw ref")
    settings = get_settings()
    signed = storage.signed_url(f"{raw_dir}/raw.json", expires_seconds=300)
    _ = settings
    return RedirectResponse(signed, status_code=302)
