"""Load test for the SocialVault HTTP API.

Run with:
    locust -f tests/load/locustfile.py --headless -u 50 -r 5 -t 1m \
        --host http://localhost:8000

Targets the read API. Ingest/process throughput is exercised by the
microbench in tests/load/bench_pipeline.py."""
from __future__ import annotations

from locust import HttpUser, between, task  # type: ignore


class ReaderUser(HttpUser):
    wait_time = between(0.5, 2.0)

    @task(3)
    def list_recent(self) -> None:
        self.client.get("/users/loadtest/items?limit=20")

    @task(2)
    def search(self) -> None:
        self.client.get("/users/loadtest/items?q=kubernetes&limit=10")

    @task(1)
    def healthz(self) -> None:
        self.client.get("/healthz")
