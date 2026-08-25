"""Queue abstraction.

The `ingest` queue carries inbound provider cycles.

A `Job` is the unit of work. It has a provider kind, a JSON-serializable
payload, and a delivery counter. Workers acknowledge success and explicitly
requeue a retryable delivery.
"""

from __future__ import annotations

import abc
import json
from dataclasses import dataclass, field
from typing import Any


@dataclass
class Job:
    kind: str
    payload: dict[str, Any]
    delivery_count: int = 0
    id: str = ""
    """Server-assigned. Empty when produced; set by the queue on enqueue."""
    extras: dict[str, Any] = field(default_factory=dict)
    _receipt: str = field(default="", repr=False, compare=False)
    """Backend receipt used for acknowledgement; never serialized."""

    def to_json(self) -> str:
        return json.dumps(
            {
                "kind": self.kind,
                "payload": self.payload,
                "delivery_count": self.delivery_count,
                "id": self.id,
                "extras": self.extras,
            },
            sort_keys=True,
        )

    @classmethod
    def from_json(cls, s: str | bytes) -> Job:
        d = json.loads(s)
        return cls(**d)


class Queue(abc.ABC):
    @abc.abstractmethod
    async def enqueue(self, q: str, job: Job) -> str: ...

    @abc.abstractmethod
    async def reserve(self, q: str, *, timeout_s: float = 5.0) -> Job | None: ...

    @abc.abstractmethod
    async def ack(self, q: str, job: Job) -> None: ...

    @abc.abstractmethod
    async def nack(self, q: str, job: Job, *, requeue: bool = True) -> None: ...

    @abc.abstractmethod
    async def size(self, q: str) -> int: ...
