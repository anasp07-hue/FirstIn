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


def smartrecruiters_http(
    summaries: list[dict[str, Any]],
    details: dict[str, dict[str, Any]],
    total: int | None = None,
) -> tuple[PoliteHttp, list[httpx.Request]]:
    """A fake SmartRecruiters API for company "acme": pages of `summaries` by limit/offset (with
    `total` as totalFound, default the real count) and `details` by posting id, else 404."""
    seen: list[httpx.Request] = []
    base = "/v1/companies/acme/postings"

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        path = request.url.path
        if path == base:
            offset = int(request.url.params.get("offset", "0"))
            limit = int(request.url.params.get("limit", "100"))
            page = summaries[offset : offset + limit]
            found = len(summaries) if total is None else total
            return httpx.Response(200, json={"totalFound": found, "content": page})
        if path.startswith(base + "/") and path.removeprefix(base + "/") in details:
            return httpx.Response(200, json=details[path.removeprefix(base + "/")])
        return httpx.Response(404, json={"code": "RESOURCE_NOT_FOUND"})

    client = make_client(httpx.MockTransport(handler))
    return PoliteHttp(client, sleep=lambda _: None), seen


def scripted_http(
    answer: Any, secrets: list[str] | None = None
) -> tuple[PoliteHttp, list[httpx.Request]]:
    """A PoliteHttp whose every request is answered by `answer(request)` (an httpx.Response);
    also returns the requests. For search APIs, whose responses depend on the query."""
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return answer(request)

    client = make_client(httpx.MockTransport(handler))
    return PoliteHttp(client, secrets=secrets or [], sleep=lambda _: None), seen
