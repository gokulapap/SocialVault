"""LLM-backed enrichment.

`LLMClient` is the contract used by the engine and processors.

Two implementations:
  * `RuleBasedClient` — fully offline. Categorizes by keyword overlap,
    summarizes by extracting the first sentence(s), tags by frequency. The
    pipeline runs end-to-end with this and produces sensible output, which
    is the trick that lets the test suite work without mocks.
  * `OpenAIClient` — production. Calls OpenAI Chat Completions and falls
    back to `RuleBasedClient` on transport / parsing failure so the
    pipeline never stalls on enrichment.

Pick the implementation via `LLM_BACKEND` in settings.
"""
from __future__ import annotations

import abc
import re
from collections import Counter
from typing import Any, Iterable

from ..core.models import Category, ProcessedItem
from ..logging import get_logger

log = get_logger(__name__)


class LLMClient(abc.ABC):
    @abc.abstractmethod
    async def enrich(self, item: ProcessedItem) -> ProcessedItem:
        """Return a copy of `item` with category, tags, and summary populated."""

    async def caption_image(self, data: bytes, mime: str | None = None) -> str | None:
        """Optional. Subclasses with vision capability override."""
        return None


# --- offline rule-based client --------------------------------------------


_KEYWORDS: dict[Category, tuple[str, ...]] = {
    Category.AI: ("llm", "gpt", "transformer", "embedding", "ai", "openai", "neural"),
    Category.SECURITY: ("security", "exploit", "cve", "ssrf", "rce", "auth", "tls", "ebpf", "seccomp"),
    Category.DEVOPS: ("kubernetes", "k8s", "docker", "ci/cd", "argocd", "helm", "ansible", "terraform"),
    Category.DATA: ("data", "warehouse", "etl", "kafka", "spark", "airflow", "duckdb", "postgres"),
    Category.PRODUCT: ("product", "roadmap", "users", "growth", "launch"),
    Category.ENGINEERING: ("engineer", "architecture", "refactor", "pattern", "design", "code"),
    Category.DESIGN: ("design", "ux", "ui", "figma", "typography"),
    Category.SCIENCE: ("research", "paper", "study", "experiment"),
    Category.BUSINESS: ("business", "revenue", "saas", "pricing", "go-to-market"),
}

_STOP = set(
    "the a an and or of to in on for with as is are was were be been being it this that"
    " if then so but at by from we i you they he she them us our your".split()
)
_TOKEN = re.compile(r"[A-Za-z][A-Za-z0-9-]{2,}")
_SENT = re.compile(r"(?<=[.!?])\s+")


class RuleBasedClient(LLMClient):
    async def enrich(self, item: ProcessedItem) -> ProcessedItem:
        text = (item.title + "\n" + item.cleaned_text).lower()
        item.category = self._categorize(text)
        item.tags = self._tags(text)
        item.summary = self._summarize(item.cleaned_text)
        return item

    @staticmethod
    def _categorize(text: str) -> Category:
        scores: dict[Category, int] = {}
        for cat, kws in _KEYWORDS.items():
            scores[cat] = sum(text.count(k) for k in kws)
        best = max(scores, key=lambda c: scores[c])
        return best if scores[best] > 0 else Category.OTHER

    @staticmethod
    def _tags(text: str, *, k: int = 5) -> list[str]:
        words = (w.lower() for w in _TOKEN.findall(text))
        words = (w for w in words if w not in _STOP)
        common = [w for w, _ in Counter(words).most_common(k)]
        return common

    @staticmethod
    def _summarize(text: str, *, max_chars: int = 320) -> str:
        if not text:
            return ""
        sentences = _SENT.split(text.strip())
        out = ""
        for s in sentences:
            if not s.strip():
                continue
            if len(out) + len(s) + 1 > max_chars:
                break
            out += (" " if out else "") + s.strip()
        return out


# --- OpenAI-backed client --------------------------------------------------


class OpenAIClient(LLMClient):
    """Wraps OpenAI chat completions for categorize/tag/summarize.

    The implementation is intentionally minimal: a single chat call returns
    a JSON object with the three fields. Robust against malformed JSON via
    fallback to the rule-based client."""

    def __init__(self, api_key: str, model: str = "gpt-4o-mini") -> None:
        self.api_key = api_key
        self.model = model
        self._fallback = RuleBasedClient()

    async def enrich(self, item: ProcessedItem) -> ProcessedItem:
        try:
            from openai import AsyncOpenAI  # type: ignore
        except ImportError:
            log.warning("openai_not_installed")
            return await self._fallback.enrich(item)
        client = AsyncOpenAI(api_key=self.api_key)
        prompt = self._build_prompt(item)
        try:
            r = await client.chat.completions.create(
                model=self.model,
                messages=[
                    {"role": "system", "content": _SYSTEM_PROMPT},
                    {"role": "user", "content": prompt},
                ],
                response_format={"type": "json_object"},
                temperature=0.0,
            )
            import json as _json
            content = r.choices[0].message.content or "{}"
            obj = _json.loads(content)
        except Exception as e:  # noqa: BLE001
            log.warning("openai_enrich_failed", err=str(e))
            return await self._fallback.enrich(item)

        item.category = _coerce_category(obj.get("category"))
        item.tags = _normalize_tags(obj.get("tags") or [])
        item.summary = obj.get("summary") or self._fallback._summarize(item.cleaned_text)
        return item

    async def caption_image(self, data: bytes, mime: str | None = None) -> str | None:
        try:
            from openai import AsyncOpenAI  # type: ignore
        except ImportError:
            return None
        import base64
        client = AsyncOpenAI(api_key=self.api_key)
        b64 = base64.b64encode(data).decode("ascii")
        url = f"data:{mime or 'image/png'};base64,{b64}"
        try:
            r = await client.chat.completions.create(
                model=self.model,
                messages=[
                    {
                        "role": "user",
                        "content": [
                            {"type": "text", "text": "Caption this image in one sentence."},
                            {"type": "image_url", "image_url": {"url": url}},
                        ],
                    }
                ],
                temperature=0.0,
            )
            return (r.choices[0].message.content or "").strip() or None
        except Exception:  # noqa: BLE001
            return None

    @staticmethod
    def _build_prompt(item: ProcessedItem) -> str:
        body = item.cleaned_text[:6000]
        cats = ", ".join(c.value for c in Category)
        return (
            f"Title: {item.title}\n\n"
            f"Body:\n{body}\n\n"
            f"Categories: {cats}\n"
            "Reply with JSON: {category, tags (5 short keywords), summary (<=4 sentences)}."
        )


_SYSTEM_PROMPT = (
    "You are an information curator. Given a piece of saved content, choose the "
    "single most appropriate category, generate 5 concise tags, and write a "
    "factual summary. Respond ONLY with the requested JSON object."
)


def _coerce_category(v: Any) -> Category:
    if isinstance(v, str):
        try:
            return Category(v.lower())
        except ValueError:
            return Category.OTHER
    return Category.OTHER


def _normalize_tags(tags: Iterable[Any]) -> list[str]:
    out: list[str] = []
    for t in tags:
        if not isinstance(t, str):
            continue
        s = t.strip().lower().replace(" ", "-")
        if 2 <= len(s) <= 30:
            out.append(s)
    return out[:8]


# --- factory ---------------------------------------------------------------


def get_llm_client(settings=None) -> LLMClient:
    from ..config import get_settings

    s = settings or get_settings()
    if s.llm_backend == "openai" and s.openai_api_key:
        return OpenAIClient(s.openai_api_key, model=s.llm_model)
    return RuleBasedClient()
