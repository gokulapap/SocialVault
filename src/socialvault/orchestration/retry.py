"""Exponential backoff with jitter, capped at `max_attempts`.

Used by the ingestion worker. The helper is explicit so retry behavior stays
easy to test and tune."""

from __future__ import annotations

import asyncio
import random
from collections.abc import Awaitable, Callable
from typing import TypeVar

T = TypeVar("T")


async def retry_with_backoff(
    fn: Callable[[], Awaitable[T]],
    *,
    max_attempts: int = 5,
    base: float = 0.5,
    cap: float = 30.0,
    retry_on: tuple[type[BaseException], ...] = (Exception,),
) -> T:
    """Run `fn` until it succeeds or attempts are exhausted.

    Last-ditch failure re-raises the underlying exception so the caller can
    push the job to the DLQ.
    """
    attempt = 0
    while True:
        try:
            return await fn()
        except retry_on as e:
            attempt += 1
            if attempt >= max_attempts:
                raise
            delay = min(cap, base * (2 ** (attempt - 1))) * (0.5 + random.random())
            await asyncio.sleep(delay)
            _ = e  # keep traceback context in scope
