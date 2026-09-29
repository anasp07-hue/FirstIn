"""PoliteHttp against a fake transport: no real network, no real sleeping."""

import httpx
import pytest

from app.sources.base import SourceError
from app.sources.http import USER_AGENT, PoliteHttp, make_client

URL = "https://api.example.com/jobs"


class FakeTime:
    """A clock that only moves when `sleep` is called, recording every wait."""

    def __init__(self) -> None:
        self.now = 1000.0
        self.sleeps: list[float] = []

    def clock(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.now += seconds


def make_http(
    responses: list[httpx.Response | Exception], time: FakeTime
) -> tuple[PoliteHttp, list[httpx.Request]]:
    """A PoliteHttp whose requests get `responses` in order; returns it and the requests seen."""
    seen: list[httpx.Request] = []
    queue = list(responses)

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        result = queue.pop(0)
        if isinstance(result, Exception):
            raise result
        return result

    client = make_client(httpx.MockTransport(handler))
    return PoliteHttp(client, sleep=time.sleep, clock=time.clock), seen


def ok(body: object = None) -> httpx.Response:
    return httpx.Response(200, json=body if body is not None else {"jobs": []})


def test_returns_parsed_json_and_sends_user_agent() -> None:
    http, seen = make_http([ok({"jobs": [1]})], FakeTime())
    assert http.get_json(URL) == {"jobs": [1]}
    assert seen[0].headers["User-Agent"] == USER_AGENT


def test_server_error_is_retried_after_backoff() -> None:
    time = FakeTime()
    http, seen = make_http([httpx.Response(503), ok()], time)
    assert http.get_json(URL) == {"jobs": []}
    assert len(seen) == 2
    assert time.sleeps and 1.0 <= time.sleeps[0] <= 1.1  # first backoff: 1 s + jitter


def test_backoff_grows_between_attempts() -> None:
    time = FakeTime()
    http, _ = make_http([httpx.Response(500), httpx.Response(502), ok()], time)
    http.get_json(URL)
    first, second = time.sleeps
    assert 1.0 <= first <= 1.1
    assert 2.0 <= second <= 2.2


def test_gives_up_after_max_attempts() -> None:
    http, seen = make_http([httpx.Response(503)] * 3, FakeTime())
    with pytest.raises(SourceError, match="HTTP 503"):
        http.get_json(URL)
    assert len(seen) == 3


def test_not_found_fails_at_once_without_retrying() -> None:
    time = FakeTime()
    http, seen = make_http([httpx.Response(404)], time)
    with pytest.raises(SourceError, match="HTTP 404"):
        http.get_json(URL)
    assert len(seen) == 1
    assert time.sleeps == []


def test_retry_after_header_sets_the_wait() -> None:
    time = FakeTime()
    http, _ = make_http([httpx.Response(429, headers={"Retry-After": "7"}), ok()], time)
    http.get_json(URL)
    assert time.sleeps == [7.0]


def test_retry_after_is_capped() -> None:
    time = FakeTime()
    http, _ = make_http([httpx.Response(429, headers={"Retry-After": "3600"}), ok()], time)
    http.get_json(URL)
    assert time.sleeps == [30.0]


@pytest.mark.parametrize(
    "error",
    [httpx.ReadTimeout("slow"), httpx.ConnectError("refused")],
    ids=["timeout", "connection"],
)
def test_transport_errors_are_retried(error: Exception) -> None:
    http, seen = make_http([error, ok()], FakeTime())
    assert http.get_json(URL) == {"jobs": []}
    assert len(seen) == 2


def test_transport_error_on_every_attempt_is_a_source_error() -> None:
    http, _ = make_http([httpx.ReadTimeout("slow")] * 3, FakeTime())
    with pytest.raises(SourceError, match="ReadTimeout"):
        http.get_json(URL)


def test_invalid_json_is_a_source_error() -> None:
    http, _ = make_http([httpx.Response(200, text="<html>not json</html>")], FakeTime())
    with pytest.raises(SourceError, match="isn't valid JSON"):
        http.get_json(URL)


def test_rate_limit_waits_between_requests_to_the_same_host() -> None:
    time = FakeTime()
    http, _ = make_http([ok(), ok()], time)
    http.get_json(URL)
    time.now += 0.25  # the next call comes 0.25 s later
    http.get_json(URL + "?page=2")
    assert time.sleeps == [pytest.approx(0.75)]


def test_rate_limit_is_per_host() -> None:
    time = FakeTime()
    http, _ = make_http([ok(), ok()], time)
    http.get_json("https://one.example.com/jobs")
    http.get_json("https://two.example.com/jobs")
    assert time.sleeps == []


def test_no_wait_when_enough_time_has_passed() -> None:
    time = FakeTime()
    http, _ = make_http([ok(), ok()], time)
    http.get_json(URL)
    time.now += 5
    http.get_json(URL)
    assert time.sleeps == []


def test_query_params_are_sent() -> None:
    http, seen = make_http([ok()], FakeTime())
    http.get_json(URL, params={"content": "true"})
    assert seen[0].url.params["content"] == "true"


@pytest.mark.parametrize("value", ["-5", "nan", "inf", "Wed, 21 Oct 2026 07:28:00 GMT"])
def test_nonsense_retry_after_falls_back_to_backoff(value: str) -> None:
    time = FakeTime()
    http, _ = make_http([httpx.Response(503, headers={"Retry-After": value}), ok()], time)
    assert http.get_json(URL) == {"jobs": []}
    assert 1.0 <= time.sleeps[0] <= 1.1


def test_a_response_over_the_size_limit_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("app.sources.http.MAX_RESPONSE_BYTES", 100)
    http, _ = make_http([httpx.Response(200, json={"jobs": ["x" * 200]})], FakeTime())
    with pytest.raises(SourceError, match="larger than 100 bytes"):
        http.get_json(URL)


def test_a_declared_length_over_the_limit_is_refused_before_reading(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("app.sources.http.MAX_RESPONSE_BYTES", 100)
    response = httpx.Response(200, headers={"Content-Length": "5000000000"}, content=b"{}")
    http, _ = make_http([response], FakeTime())
    with pytest.raises(SourceError, match="larger than"):
        http.get_json(URL)
