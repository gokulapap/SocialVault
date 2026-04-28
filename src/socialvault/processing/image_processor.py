"""ImageProcessor — screenshots, infographics, photos.

Pipeline:
  1. Read asset bytes from RAW.
  2. Run OCR (Tesseract via pytesseract) if available.
  3. Ask the LLM client for a caption (vision API) if configured.
  4. Combine OCR text + caption into the cleaned_text body.

The image asset bytes are never modified — the processor only *reads* them.
"""
from __future__ import annotations

import io

from ..core.exceptions import ProcessingError
from ..core.models import ContentType, MediaRef, ProcessingResult, RawRef
from ..core.registry import register_processor
from .base import Processor, ProcessorContext


@register_processor(ContentType.IMAGE.value)
class ImageProcessor(Processor):
    name = "image"
    version = "1.0.0"
    content_types = (ContentType.IMAGE,)

    async def process(self, ref: RawRef, ctx: ProcessorContext) -> ProcessingResult:
        meta = ctx.reader.read_metadata(ref)
        if not meta.asset_filename:
            raise ProcessingError("image has no asset")
        data = ctx.reader.read_asset(ref, meta.asset_filename)

        ocr_text = self._ocr(data)

        caption: str | None = None
        if ctx.enrichment is not None and hasattr(ctx.enrichment, "caption_image"):
            try:
                caption = await ctx.enrichment.caption_image(data, mime=meta.asset_mime)
            except Exception:  # noqa: BLE001
                caption = None

        payload = ctx.reader.read_payload(ref)
        title = (
            payload.get("title")
            or payload.get("caption")
            or caption
            or meta.asset_filename
            or "image"
        )
        body_parts = []
        if caption:
            body_parts.append(f"Caption: {caption}")
        if ocr_text:
            body_parts.append(f"OCR text:\n{ocr_text}")
        cleaned = "\n\n".join(body_parts).strip() or "(no extractable text)"

        item = self.base_item(ref, title=title, cleaned_text=cleaned)
        item.source_url = payload.get("url") or payload.get("source_url")
        item.media_refs = [MediaRef(kind="image", raw_path=ref.path + "/" + meta.asset_filename)]
        item.extra = {"ocr_chars": len(ocr_text), "has_caption": caption is not None}
        return ProcessingResult(item=item)

    @staticmethod
    def _ocr(data: bytes) -> str:
        try:
            import pytesseract  # type: ignore
            from PIL import Image  # type: ignore
        except ImportError:  # pragma: no cover
            return ""
        try:
            with Image.open(io.BytesIO(data)) as img:
                return pytesseract.image_to_string(img).strip()
        except Exception:  # noqa: BLE001 — bad image, keep going
            return ""
