"""VideoProcessor — YouTube videos, short-form video, podcasts.

Two paths:

  1. The provider already supplied a transcript (rare for YouTube, common
     for our tests / Pocket podcast feeds with metadata). Use it directly.
  2. The payload is a YouTube link → fetch the transcript via
     youtube-transcript-api. Falls back to the description if unavailable.

For Whisper-style audio transcription, see `processing/audio_transcribe.py`
(stubbed; deferred behind a feature flag).
"""
from __future__ import annotations

from typing import Any

from ..core.models import ContentType, MediaRef, ProcessingResult, RawRef
from ..core.registry import register_processor
from .base import Processor, ProcessorContext


@register_processor(ContentType.VIDEO.value)
class VideoProcessor(Processor):
    name = "video"
    version = "1.0.0"
    content_types = (ContentType.VIDEO,)

    async def process(self, ref: RawRef, ctx: ProcessorContext) -> ProcessingResult:
        payload: dict[str, Any] = ctx.reader.read_payload(ref)

        # 1. Inline transcript.
        transcript: str | None = payload.get("transcript")
        if not transcript:
            transcript = self._fetch_transcript(payload.get("id") or payload.get("video_id"))

        body_parts = []
        if transcript:
            body_parts.append(transcript.strip())
        else:
            desc = payload.get("description") or ""
            if desc:
                body_parts.append(desc.strip())

        title = payload.get("title") or "(untitled video)"
        cleaned = "\n\n".join(body_parts) or "(no transcript)"
        item = self.base_item(ref, title=title, cleaned_text=cleaned)
        item.source_url = payload.get("url") or (
            f"https://www.youtube.com/watch?v={payload.get('id')}" if payload.get("id") else None
        )
        item.author = payload.get("channel") or payload.get("author")
        thumb = (
            (payload.get("thumbnails") or {}).get("medium", {}).get("url")
            if isinstance(payload.get("thumbnails"), dict)
            else None
        )
        item.media_refs = [MediaRef(kind="video", url=item.source_url, thumbnail=thumb)]
        item.extra = {
            "duration_s": payload.get("duration_s"),
            "has_transcript": bool(transcript),
        }
        return ProcessingResult(item=item)

    @staticmethod
    def _fetch_transcript(video_id: str | None) -> str | None:
        if not video_id:
            return None
        try:
            from youtube_transcript_api import YouTubeTranscriptApi  # type: ignore
        except ImportError:
            return None
        try:
            chunks = YouTubeTranscriptApi.get_transcript(video_id)
        except Exception:  # noqa: BLE001
            return None
        return " ".join(c.get("text", "") for c in chunks).strip() or None
