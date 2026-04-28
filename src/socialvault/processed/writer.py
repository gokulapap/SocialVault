"""ProcessedWriter — turns a ProcessedItem into an on-disk record.

Two artifacts per record:

  vault/{user}/processed/{cat}/{provider}/YYYY-MM-DD/{slug}-{id}.md
  vault/{user}/index/index.json    (rolled up by IndexStore)

Reprocessing: when an item with the same `id` already exists, the previous
markdown file is moved to `processed/_archive/{old_processor_version}/...`
and a new file is written. RAW is never touched.
"""
from __future__ import annotations

from typing import Any

from ..core.ids import slug_for
from ..core.models import ProcessedItem
from ..logging import get_logger
from ..storage.base import StorageBackend
from ..storage.paths import PathBuilder
from .index import IndexStore

log = get_logger(__name__)


class ProcessedWriter:
    def __init__(self, storage: StorageBackend) -> None:
        self.storage = storage
        self.index = IndexStore(storage)

    def write(self, item: ProcessedItem) -> str:
        """Persist the processed record. Returns the markdown path written."""
        slug = slug_for(item.title, item.id)
        ts = item.created_at or item.ingested_at
        md_path = PathBuilder.processed_md(
            item.user_id,
            item.category.value,
            item.provider,
            ts,
            slug,
            item.id,
        )

        # Archive prior version if present (reprocessing path).
        existing = self.index.get(item.user_id, item.id)
        if existing is not None and existing.get("md_path") and existing.get("processor_version") != item.processor_version:
            self._archive(existing["md_path"], existing["processor_version"])

        markdown = self._render_markdown(item)
        # Processed layer is mutable — atomic write via tmp file in the
        # storage backend.
        self.storage.put(md_path, markdown.encode("utf-8"), immutable=False)

        self.index.upsert(
            item.user_id,
            item.id,
            {
                "id": item.id,
                "title": item.title,
                "summary": item.summary,
                "category": item.category.value,
                "tags": item.tags,
                "provider": item.provider,
                "content_type": item.content_type.value,
                "source_url": item.source_url,
                "author": item.author,
                "created_at": item.created_at.isoformat() if item.created_at else None,
                "ingested_at": item.ingested_at.isoformat(),
                "processed_at": item.processed_at.isoformat(),
                "raw_ref_path": item.raw_ref_path,
                "processor_name": item.processor_name,
                "processor_version": item.processor_version,
                "md_path": md_path,
            },
        )
        if item.embeddings is not None:
            self.index.upsert_embedding(item.user_id, item.id, item.embeddings)

        log.info(
            "processed.write",
            user=item.user_id,
            id=item.id,
            category=item.category.value,
            md_path=md_path,
        )
        return md_path

    # --- internals ----------------------------------------------------------

    def _archive(self, old_md_path: str, old_version: str) -> None:
        try:
            data = self.storage.get(old_md_path)
        except Exception:  # noqa: BLE001
            return
        archive_path = PathBuilder.archive_md(old_md_path, old_version)
        self.storage.put(archive_path, data, immutable=False)
        try:
            self.storage.delete(old_md_path)
        except Exception:  # noqa: BLE001 — best-effort
            pass

    def _render_markdown(self, item: ProcessedItem) -> str:
        front: dict[str, Any] = {
            "id": item.id,
            "title": item.title,
            "provider": item.provider,
            "content_type": item.content_type.value,
            "category": item.category.value,
            "tags": item.tags,
            "author": item.author,
            "source_url": item.source_url,
            "created_at": item.created_at.isoformat() if item.created_at else None,
            "ingested_at": item.ingested_at.isoformat(),
            "processed_at": item.processed_at.isoformat(),
            "processor": f"{item.processor_name}@{item.processor_version}",
            "raw_ref": item.raw_ref_path,
        }
        lines = ["---"]
        for k, v in front.items():
            if v is None:
                continue
            if isinstance(v, list):
                lines.append(f"{k}:")
                for x in v:
                    lines.append(f"  - {x}")
            else:
                lines.append(f"{k}: {v}")
        lines.append("---")
        lines.append("")
        lines.append(f"# {item.title}")
        lines.append("")
        if item.summary:
            lines.append("## Summary")
            lines.append("")
            lines.append(item.summary)
            lines.append("")
        lines.append("## Content")
        lines.append("")
        lines.append(item.cleaned_text)
        lines.append("")
        if item.media_refs:
            lines.append("## Media")
            for m in item.media_refs:
                lines.append(f"- [{m.kind}] {m.url or m.raw_path}")
        return "\n".join(lines)
