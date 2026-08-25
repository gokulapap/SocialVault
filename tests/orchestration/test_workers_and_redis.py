from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator

import pytest

from socialvault.core.models import AuthContext, Checkpoint, ContentType, ProviderItem
from socialvault.core.registry import register_provider
from socialvault.orchestration.memory_queue import MemoryQueue
from socialvault.orchestration.queue import Job
from socialvault.orchestration.redis_queue import RedisQueue
from socialvault.orchestration.workers import INGEST_QUEUE, IngestionWorker, drain_until_idle
from socialvault.providers.base import SimpleProviderPlugin
from socialvault.providers.checkpoint import CheckpointStore
from socialvault.raw.index import RawIndex


@register_provider("slow_test")
class SlowTestProvider(SimpleProviderPlugin):
    name = "slow_test"

    async def authenticate(self) -> AuthContext:
        return AuthContext(provider=self.name)

    async def fetch_items(self, since: Checkpoint) -> AsyncIterator[ProviderItem]:
        await asyncio.sleep(1.0)
        for external_id in ("newest", "older"):
            if since.cursor == external_id:
                return
            yield ProviderItem(
                external_id=external_id,
                provider=self.name,
                user_id=self.user_id,
                content_type=ContentType.TEXT,
                payload={"id": external_id},
            )


@pytest.mark.asyncio
async def test_drain_waits_for_active_job_and_checkpoints_newest(storage):
    queue = MemoryQueue()
    worker = IngestionWorker(queue, storage)

    await worker.kick("slow_test", "u1")
    await asyncio.wait_for(
        drain_until_idle([worker], queue, qs=[INGEST_QUEUE]),
        timeout=5.0,
    )

    assert len(RawIndex(storage).list("u1")) == 2
    checkpoint = CheckpointStore(storage).get("u1", "slow_test")
    assert checkpoint.cursor == "newest"

    await worker.kick("slow_test", "u1")
    await asyncio.wait_for(
        drain_until_idle([worker], queue, qs=[INGEST_QUEUE]),
        timeout=5.0,
    )
    assert len(RawIndex(storage).list("u1")) == 2


class FakeRedis:
    def __init__(self, reserved: str) -> None:
        self.reserved = reserved
        self.removed: list[str] = []
        self.requeued: list[str] = []

    async def blmove(self, *_args):
        return self.reserved

    async def lrem(self, _key: str, _count: int, value: str) -> None:
        self.removed.append(value)

    async def rpush(self, _key: str, value: str) -> None:
        self.requeued.append(value)


@pytest.mark.asyncio
async def test_redis_ack_uses_the_exact_reserved_payload():
    original = Job(kind="demo", payload={"provider": "demo"}, id="job-1")
    fake = FakeRedis(original.to_json())
    queue = object.__new__(RedisQueue)
    queue._r = fake
    queue.ns = "sv"

    reserved = await queue.reserve("ingest", timeout_s=1)
    assert reserved is not None
    assert reserved.delivery_count == 1
    await queue.ack("ingest", reserved)

    assert fake.removed == [original.to_json()]


@pytest.mark.asyncio
async def test_redis_nack_requeues_incremented_delivery_count():
    original = Job(kind="demo", payload={"provider": "demo"}, id="job-1")
    fake = FakeRedis(original.to_json())
    queue = object.__new__(RedisQueue)
    queue._r = fake
    queue.ns = "sv"

    reserved = await queue.reserve("ingest", timeout_s=1)
    assert reserved is not None
    await queue.nack("ingest", reserved)

    assert fake.removed == [original.to_json()]
    assert Job.from_json(fake.requeued[0]).delivery_count == 1


@pytest.mark.asyncio
async def test_single_worker_startup_recovers_abandoned_jobs():
    class RecoveryRedis:
        def __init__(self) -> None:
            self.values = ["job-1", "job-2"]

        async def lmove(self, *_args):
            return self.values.pop() if self.values else None

    queue = object.__new__(RedisQueue)
    queue._r = RecoveryRedis()
    queue.ns = "sv"

    assert await queue.recover_inflight("ingest") == 2
