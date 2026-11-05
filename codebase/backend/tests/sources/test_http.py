"""PoliteHttp against a fake transport: no real network, no real sleeping."""

import json
import logging
import threading

import httpx
import pytest

from app.sources.base import BudgetSpent, SourceError
from app.sources.budget import CallBudget
from app.sources.http import (
    HOST_MIN_INTERVAL_S,
    USER_AGENT,
    PoliteHttp,
    make_client,
    scrub,
)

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


# --- Stage 9b: POST, per-host intervals, call budgets, keys kept out of errors ---

SECRET = "s3cr3t/key+v@l"  # has characters that change when percent-encoded


def test_post_json_sends_the_body_as_json_and_retries_server_errors() -> None:
    http, seen = make_http([httpx.Response(503), ok({"jobs": [2]})], FakeTime())
    assert http.post_json(URL, {"keywords": "intern"}) == {"jobs": [2]}
    assert [request.method for request in seen] == ["POST", "POST"]
    assert json.loads(seen[1].content) == {"keywords": "intern"}
    assert seen[1].headers["Content-Type"] == "application/json"


def test_list_params_repeat_the_parameter() -> None:
    http, seen = make_http([ok()], FakeTime())
    http.get_json(URL, params={"level": ["Internship", "Entry Level"], "page": "0"})
    assert seen[0].url.params.get_list("level") == ["Internship", "Entry Level"]


def test_a_host_with_its_own_interval_waits_longer() -> None:
    time = FakeTime()
    seen: list[httpx.Request] = []
    client = make_client(httpx.MockTransport(lambda r: seen.append(r) or ok()))
    http = PoliteHttp(
        client, host_intervals={"slow.example.com": 2.5}, sleep=time.sleep, clock=time.clock
    )
    for url in ("https://slow.example.com/a", "https://slow.example.com/b"):
        http.get_json(url)
    http.get_json("https://api.example.com/a")
    http.get_json("https://api.example.com/b")
    assert time.sleeps == [2.5, 1.0]


def test_adzuna_gets_its_own_interval_by_default() -> None:
    assert HOST_MIN_INTERVAL_S["api.adzuna.com"] == 2.5


def test_every_attempt_spends_from_the_budget() -> None:
    budget = CallBudget(daily_limit=10)
    http, seen = make_http([httpx.Response(429), ok()], FakeTime())
    http.get_json(URL, budget=budget)
    assert budget.made == 2 == len(seen)


def test_a_spent_budget_stops_the_request_before_it_is_sent() -> None:
    budget = CallBudget(daily_limit=5)
    budget.start(used_today=5, used_total=5)
    http, seen = make_http([ok()], FakeTime())
    with pytest.raises(BudgetSpent, match="daily call budget of 5"):
        http.get_json(URL, budget=budget)
    assert seen == []


def test_a_budget_running_out_between_retries_stops_the_retries() -> None:
    budget = CallBudget(daily_limit=1)
    http, seen = make_http([httpx.Response(503), ok()], FakeTime())
    with pytest.raises(BudgetSpent):
        http.get_json(URL, budget=budget)
    assert len(seen) == 1


def test_a_spent_budget_is_not_a_source_error() -> None:
    # Adapters catch SourceError for one item and carry on; a spent budget must get past them.
    assert not issubclass(BudgetSpent, SourceError)


def _secret_http(responses: list[httpx.Response | Exception]) -> PoliteHttp:
    queue = list(responses)

    def handler(request: httpx.Request) -> httpx.Response:
        result = queue.pop(0)
        if isinstance(result, Exception):
            raise result
        return result

    client = make_client(httpx.MockTransport(handler))
    return PoliteHttp(client, secrets=[SECRET], sleep=lambda _: None)


def _forms(secret: str) -> list[str]:
    from urllib.parse import quote, quote_plus

    return [secret, quote(secret, safe=""), quote(secret), quote_plus(secret)]


@pytest.mark.parametrize(
    "responses",
    [
        [httpx.Response(404)],
        [httpx.Response(500)] * 3,
        [httpx.ReadTimeout("timed out")] * 3,
        [httpx.Response(200, content=b"not json")],
        [httpx.TooManyRedirects("too many")],
    ],
    ids=["404", "500 after retries", "timeout", "invalid json", "redirect loop"],
)
def test_keys_never_appear_in_errors(responses: list[httpx.Response | Exception]) -> None:
    http = _secret_http(responses)
    url = f"https://jooble.example/api/{quote_path(SECRET)}"
    with pytest.raises(SourceError) as caught:
        http.post_json(url, {"keywords": "x"})
    message = str(caught.value)
    assert "***" in message
    assert not any(form in message for form in _forms(SECRET))
    # No chained httpx error (it would repeat the URL in a logged traceback).
    error = caught.value
    assert error.__cause__ is None and (error.__context__ is None or error.__suppress_context__)


def test_keys_in_query_params_are_scrubbed() -> None:
    http = _secret_http([httpx.Response(401)])
    with pytest.raises(SourceError) as caught:
        http.get_json("https://api.example.com/search", params={"app_key": SECRET})
    assert not any(form in str(caught.value) for form in _forms(SECRET))


def test_an_invalid_url_is_a_scrubbed_source_error() -> None:
    http = _secret_http([])
    with pytest.raises(SourceError) as caught:
        http.get_json(f"https://exa\x00mple.com/{SECRET}")
    assert SECRET not in str(caught.value)


def test_scrub_replaces_every_form_and_ignores_blank_secrets() -> None:
    text = " ".join(_forms(SECRET))
    assert scrub(text, ["", SECRET]) == " ".join(["***"] * 4)
    assert scrub("nothing here", [""]) == "nothing here"


def test_no_request_url_is_logged(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)
    http = _secret_http([ok(), httpx.Response(404)])
    http.get_json("https://api.example.com/search", params={"app_key": SECRET})
    with pytest.raises(SourceError):
        http.get_json("https://api.example.com/search", params={"app_key": SECRET})
    assert not any(form in caplog.text for form in _forms(SECRET))


def quote_path(secret: str) -> str:
    from urllib.parse import quote

    return quote(secret, safe="")


# --- Stage 9a2: thread-safe rate limit, transient errors ---


def test_slots_are_booked_one_interval_apart() -> None:
    time = FakeTime()
    http, _ = make_http([], time)
    # The clock doesn't move: three requests at once wait 0, 1 and 2 s.
    assert [http._reserve("api.example.com") for _ in range(3)] == [0.0, 1.0, 2.0]
    assert http._reserve("other.example.com") == 0.0


def test_threads_never_get_the_same_slot() -> None:
    """Without the lock, two threads could read the same last slot and send at once."""
    http, _ = make_http([], FakeTime())  # a fixed clock: every wait is slot number x 1 s
    waits: list[float] = []
    waits_lock = threading.Lock()
    start = threading.Barrier(8)

    def book() -> None:
        start.wait()
        for _ in range(50):
            wait = http._reserve("api.example.com")
            with waits_lock:
                waits.append(wait)

    threads = [threading.Thread(target=book) for _ in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert sorted(waits) == [float(n) for n in range(400)]


@pytest.mark.parametrize(
    ("responses", "transient"),
    [
        ([httpx.Response(503)] * 3, True),
        ([httpx.Response(429)] * 3, True),
        ([httpx.ConnectError("refused")] * 3, True),
        ([httpx.Response(404)], False),
        ([httpx.Response(200, text="not json")], False),
    ],
)
def test_errors_say_whether_the_host_looked_unwell(
    responses: list[httpx.Response | Exception], transient: bool
) -> None:
    http, _ = make_http(responses, FakeTime())
    with pytest.raises(SourceError) as caught:
        http.get_json(URL)
    assert caught.value.transient is transient


def test_the_muse_is_spaced_to_its_keyless_limit_without_a_key() -> None:
    from app.sources.http import HOST_MIN_INTERVAL_S, MUSE_HOST, host_intervals

    assert host_intervals(muse_key=False)[MUSE_HOST] == 7.2  # 500 requests an hour
    assert MUSE_HOST not in host_intervals(muse_key=True)
    assert MUSE_HOST not in HOST_MIN_INTERVAL_S  # the shared default is left alone
