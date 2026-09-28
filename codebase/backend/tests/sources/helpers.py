"""Shared helpers for adapter tests: saved fixtures and a fake HTTP layer."""

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx

from app.sources.base import RawJob
from app.sources.http import PoliteHttp, make_client

FIXTURES = Path(__file__).parent / "fixtures"
FETCHED_AT = datetime(2026, 9, 27, 12, 0, tzinfo=UTC)


def load_fixture(name: str) -> Any:
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def raw_job(source: str, payload: dict[str, Any], company: str = "Acme") -> RawJob:
    return RawJob(
        source=source, board="acme", company=company, payload=payload, fetched_at=FETCHED_AT
    )


def fake_http(response: httpx.Response) -> tuple[PoliteHttp, list[httpx.Request]]:
    """A PoliteHttp that answers every request with `response`; also returns the requests."""
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return response

    client = make_client(httpx.MockTransport(handler))
    return PoliteHttp(client, sleep=lambda _: None), seen
