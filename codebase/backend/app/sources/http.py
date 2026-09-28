"""`PoliteHttp`: the one way sources make HTTP requests.

Being polite to free public APIs is part of the deal for using them, and it keeps us from being
blocked. Every request goes through `get_json`, which adds:

- **Timeouts**, so one hung server can't stall the whole run.
- **Retries with exponential backoff**: temporary failures (timeouts, 429 Too Many Requests,
  5xx server errors) are retried after 1 s, then 2 s, plus a little random *jitter* so many
  clients don't retry in lockstep. A `Retry-After` header from the server wins. Permanent
  failures (404, 403, ...) fail at once, because retrying can't fix them.
- **A rate limit** of one request per second per host, so a long company list never hammers
  one API.
- **A descriptive User-Agent** naming the project (never the user).
"""

import math
import random
import time
from collections.abc import Callable
from typing import Any
from urllib.parse import urlsplit

import httpx

from app.sources.base import SourceError

USER_AGENT = "auto-job/0.1 (personal job-search assistant; low-volume, respects rate limits)"
TIMEOUT = httpx.Timeout(connect=5.0, read=20.0, write=5.0, pool=5.0)
RETRY_STATUSES = {429, 500, 502, 503, 504}
MAX_RETRY_AFTER_S = 30.0


def make_client(transport: httpx.BaseTransport | None = None) -> httpx.Client:
    """An httpx client with our timeouts and User-Agent. Tests pass a fake `transport`."""
    return httpx.Client(
        headers={"User-Agent": USER_AGENT},
        timeout=TIMEOUT,
        follow_redirects=True,
        transport=transport,
    )


class PoliteHttp:
    def __init__(
        self,
        client: httpx.Client,
        *,
        min_interval_s: float = 1.0,
        max_attempts: int = 3,
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        # sleep and clock are parameters so tests can run instantly and check the waits.
        self._client = client
        self._min_interval_s = min_interval_s
        self._max_attempts = max_attempts
        self._sleep = sleep
        self._clock = clock
        self._last_request_at: dict[str, float] = {}  # host -> clock() of its last request

    def get_json(self, url: str, params: dict[str, str] | None = None) -> Any:
        """GET `url` and return the parsed JSON body. Raises SourceError when it can't."""
        for attempt in range(1, self._max_attempts + 1):
            is_last = attempt == self._max_attempts
            self._wait_for_rate_limit(url)
            try:
                response = self._client.get(url, params=params)
            except httpx.TransportError as error:  # timeouts, refused connections, DNS, ...
                if is_last:
                    raise SourceError(f"{type(error).__name__} for {url}") from error
                self._sleep(self._backoff(attempt))
                continue

            if response.status_code in RETRY_STATUSES and not is_last:
                self._sleep(self._retry_after(response) or self._backoff(attempt))
                continue
            if response.is_error:
                raise SourceError(f"HTTP {response.status_code} {response.reason_phrase} for {url}")
            try:
                return response.json()
            except ValueError as error:
                raise SourceError(f"response from {url} isn't valid JSON") from error
        raise AssertionError("unreachable: the last attempt always returns or raises")

    def _wait_for_rate_limit(self, url: str) -> None:
        host = urlsplit(url).netloc
        last = self._last_request_at.get(host)
        if last is not None:
            remaining = self._min_interval_s - (self._clock() - last)
            if remaining > 0:
                self._sleep(remaining)
        self._last_request_at[host] = self._clock()

    @staticmethod
    def _backoff(attempt: int) -> float:
        """1 s after the first failure, 2 s after the second, ... plus up to 10% jitter."""
        base = 2.0 ** (attempt - 1)
        return base + random.uniform(0, base * 0.1)

    @staticmethod
    def _retry_after(response: httpx.Response) -> float | None:
        """The server's `Retry-After` in seconds, capped. Ignored (None) when it isn't a sensible
        number of seconds, including the HTTP-date form."""
        try:
            seconds = float(response.headers.get("Retry-After", ""))
        except ValueError:
            return None
        if not math.isfinite(seconds) or seconds < 0:
            return None
        return min(seconds, MAX_RETRY_AFTER_S)
