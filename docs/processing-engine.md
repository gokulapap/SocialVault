# Processing engine

A processor turns a `RawRef` into a `ProcessedItem`. It owns nothing else
— enrichment, dedupe, indexing, and writing happen in the engine.

## The contract

```python
from socialvault.processing import Processor, ProcessorContext
from socialvault.core.models import ContentType, ProcessingResult, RawRef
from socialvault.core.registry import register_processor


@register_processor(ContentType.PDF.value)
class PDFProcessor(Processor):
    name = "pdf"
    version = "1.0.0"
    content_types = (ContentType.PDF,)

    async def process(self, ref: RawRef, ctx: ProcessorContext) -> ProcessingResult:
        meta = ctx.reader.read_metadata(ref)
        data = ctx.reader.read_asset(ref, meta.asset_filename)
        text = self._extract(data)
        item = self.base_item(ref, title="...", cleaned_text=text)
        return ProcessingResult(item=item)
```

## What the engine does for you

After `process()` returns, the engine:

1. Calls `ctx.enrichment.enrich(item)` if an LLM client is wired up
   (categorize, tag, summarize).
2. Calls `ctx.embedder.embed(item.cleaned_text)` and attaches the vector.
3. Runs hash dedupe and (if there are embeddings) semantic dedupe.
4. Writes the markdown via `ProcessedWriter`, updates the JSON index, and
   archives the previous version's markdown if `version` changed.

A processor never has to think about any of that.

## When to bump `version`

Bump the `version` string when:

- The cleaned-text representation changes (better extraction, OCR fix).
- The schema of `extra` changes (added/removed fields).
- The summarization heuristic changes.

Do not bump the version for bug fixes that don't change output. Reprocessing
costs money in production (LLM + embedding spend), so it should be a
deliberate choice.

## Reprocessing

The engine exposes a `reprocess(user, content_type=, provider=, since=)`
method. It iterates RAW (no mutation), re-runs the processor, archives
the prior markdown, and writes a new one. The CLI wraps this:

```bash
socialvault reprocess --user gokul --type pdf
```

## Reading RAW safely

Processors get a `RawReader` via `ctx.reader`. There is no `RawWriter` in
the context — by design. If your processor wants to *cache* expensive
intermediate state (e.g. a Whisper transcription), put it under
`processed/_cache/{processor}/...` rather than back into RAW.
