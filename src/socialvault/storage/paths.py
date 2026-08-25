"""Centralized path conventions. Every path in the vault is built here so
the layout cannot drift between writers and readers.

Layout:
  vault/{user}/raw/{provider}/{type}/YYYY/MM/DD/{raw_id}/
      raw.json         — the original provider payload
      metadata.json    — RawRecord envelope
      <asset_filename> — optional binary
  vault/{user}/index/items.json        — item index (RawIndex)
  vault/{user}/index/checkpoints.json  — per-provider cursors
  vault/{user}/index/dlq.jsonl         — dead-letter queue
"""

from __future__ import annotations

from datetime import datetime

from ..core.ids import safe_segment
from ..core.models import ContentType, RawRef


class PathBuilder:
    @staticmethod
    def raw_prefix(
        user_id: str,
        provider: str | None = None,
        content_type: ContentType | None = None,
    ) -> str:
        parts = ["vault", safe_segment(user_id), "raw"]
        if provider is not None:
            parts.append(safe_segment(provider))
            if content_type is not None:
                parts.append(safe_segment(content_type.value))
        return "/".join(parts) + "/"

    @staticmethod
    def raw_dir(
        user_id: str,
        provider: str,
        content_type: ContentType,
        when: datetime,
        raw_id: str,
    ) -> str:
        return "/".join(
            [
                "vault",
                safe_segment(user_id),
                "raw",
                safe_segment(provider),
                safe_segment(content_type.value),
                f"{when.year:04d}",
                f"{when.month:02d}",
                f"{when.day:02d}",
                safe_segment(raw_id),
            ]
        )

    @classmethod
    def raw_payload(cls, ref: RawRef, when: datetime) -> str:
        return (
            cls.raw_dir(ref.user_id, ref.provider, ref.content_type, when, ref.raw_id) + "/raw.json"
        )

    @classmethod
    def raw_metadata(cls, ref: RawRef, when: datetime) -> str:
        return (
            cls.raw_dir(ref.user_id, ref.provider, ref.content_type, when, ref.raw_id)
            + "/metadata.json"
        )

    @classmethod
    def raw_asset(cls, ref: RawRef, when: datetime, filename: str) -> str:
        return (
            cls.raw_dir(ref.user_id, ref.provider, ref.content_type, when, ref.raw_id)
            + f"/{safe_segment(filename)}"
        )

    @staticmethod
    def items_index(user_id: str) -> str:
        return f"vault/{safe_segment(user_id)}/index/items.json"

    @staticmethod
    def checkpoints(user_id: str) -> str:
        return f"vault/{safe_segment(user_id)}/index/checkpoints.json"

    @staticmethod
    def dlq(user_id: str) -> str:
        return f"vault/{safe_segment(user_id)}/index/dlq.jsonl"
