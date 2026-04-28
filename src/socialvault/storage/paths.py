"""Centralized path conventions. Every path in the vault is built here so
the layout cannot drift between writers and readers."""
from __future__ import annotations

from datetime import datetime

from ..core.ids import safe_segment
from ..core.models import ContentType, RawRef


class PathBuilder:
    """Builds canonical paths for both layers.

    RAW:
      vault/{user}/raw/{provider}/{type}/YYYY/MM/DD/{raw_id}/{file}
    Processed:
      vault/{user}/processed/{category}/{provider}/YYYY-MM-DD/{slug}-{id}.md
      vault/{user}/index/index.json
      vault/{user}/index/embeddings.json
      vault/{user}/index/checkpoints.json
      vault/{user}/index/dlq.jsonl
    """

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
        return cls.raw_dir(ref.user_id, ref.provider, ref.content_type, when, ref.raw_id) + "/raw.json"

    @classmethod
    def raw_metadata(cls, ref: RawRef, when: datetime) -> str:
        return cls.raw_dir(ref.user_id, ref.provider, ref.content_type, when, ref.raw_id) + "/metadata.json"

    @classmethod
    def raw_asset(cls, ref: RawRef, when: datetime, filename: str) -> str:
        return cls.raw_dir(ref.user_id, ref.provider, ref.content_type, when, ref.raw_id) + f"/{safe_segment(filename)}"

    @staticmethod
    def processed_md(
        user_id: str,
        category: str,
        provider: str,
        when: datetime,
        slug: str,
        item_id: str,
    ) -> str:
        ymd = f"{when.year:04d}-{when.month:02d}-{when.day:02d}"
        return "/".join(
            [
                "vault",
                safe_segment(user_id),
                "processed",
                safe_segment(category),
                safe_segment(provider),
                ymd,
                f"{safe_segment(slug)}-{safe_segment(item_id)}.md",
            ]
        )

    @staticmethod
    def index(user_id: str) -> str:
        return f"vault/{safe_segment(user_id)}/index/index.json"

    @staticmethod
    def embeddings(user_id: str) -> str:
        return f"vault/{safe_segment(user_id)}/index/embeddings.json"

    @staticmethod
    def checkpoints(user_id: str) -> str:
        return f"vault/{safe_segment(user_id)}/index/checkpoints.json"

    @staticmethod
    def dlq(user_id: str) -> str:
        return f"vault/{safe_segment(user_id)}/index/dlq.jsonl"

    @staticmethod
    def archive_md(orig_path: str, processor_version: str) -> str:
        # processed/foo/bar.md  ->  processed/_archive/{ver}/foo/bar.md
        idx = orig_path.find("/processed/")
        if idx < 0:
            return orig_path
        head = orig_path[: idx + len("/processed/")]
        tail = orig_path[idx + len("/processed/") :]
        return f"{head}_archive/{safe_segment(processor_version)}/{tail}"
