"""`PoliteHttp`: the one way sources make HTTP requests.

Being polite to free public APIs is part of the deal for using them, and it keeps us from being
blocked. Every request goes through `get_json` or `post_json`, which add:

- **Timeouts**, so one hung server can't stall the whole run.
- **Retries with exponential backoff**: temporary failures (timeouts, 429 Too Many Requests,
  5xx server errors) are retried after 1 s, then 2 s, plus a little random *jitter* so many
  clients don't retry in lockstep. A `Retry-After` header from the server wins. Permanent
  failures (404, 403, ...) fail at once, because retrying can't fix them.
- **A rate limit** of one request per second per host, so a long company list never hammers
  one API. Hosts that allow less get their own interval (`HOST_MIN_INTERVAL_S`). It holds across
  threads (the refresh fetches several hosts at once, app/ingest/fetch_pass.py): each request
  books its host's next free slot under a lock, then waits for it outside the lock (`_reserve`).
- **A call budget** (optional, per request): keyed search APIs have small quotas, and every
  attempt, retries included, counts against them (app/sources/budget.py).
- **No API keys in errors.** Some APIs take the key in the URL (Jooble puts it in the path), and
  error messages name the URL. Every known key is replaced with `***` in every error this
  raises, whatever form it's in (`scrub`). httpx's own request log is turned down for the same
  reason.
- **A descriptive User-Agent** naming the project (never the user).
- **A size limit** on responses, read in chunks and stopped once it's passed, so a broken or
  hostile server can't fill memory or the database.
"""

import json
import logging
import math
import random
import threading
import time
from collections.abc import Callable, Mapping, Sequence
from typing import Any
from urllib.parse import quote, quote_plus, urlsplit

import httpx

from app.sources.base import SourceError
from app.sources.budget import CallBudget

log = logging.getLogger(__name__)
# httpx logs every request's full URL at INFO, and some URLs carry an API key. Keep it quiet even
# if someone turns on INFO logging for the app.
logging.getLogger("httpx").setLevel(logging.WARNING)

Params = Mapping[str, str | Sequence[str]]  # a list value repeats the parameter (?a=1&a=2)

USER_AGENT = "auto-job/0.1 (personal job-search assistant; low-volume, respects rate limits)"
TIMEOUT = httpx.Timeout(connect=5.0, read=20.0, write=5.0, pool=5.0)
RETRY_STATUSES = {429, 500, 502, 503, 504}
MAX_RETRY_AFTER_S = 30.0
# The largest real board is a few MB (about 900 jobs with descriptions); this leaves lots of room.
# It counts decompressed bytes, so a small gzip "zip bomb" can't get around it.
MAX_RESPONSE_BYTES = 50_000_000
# Hosts whose own rate limit is stricter than one request per second. Adzuna allows 25 calls a
# minute. These are facts about the APIs, not user settings, so they live here, not in config.
HOST_MIN_INTERVAL_S = {"api.adzuna.com": 2.5}
# The Muse allows 500 requests an hour without a key (3,600 with MUSE_API_KEY), and it's read once
# per dashboard, so without a key its requests are spaced to stay under that (host_intervals).
MUSE_HOST = "www.themuse.com"
MUSE_KEYLESS_INTERVAL_S = 3600 / 500


def host_intervals(muse_key: bool) -> dict[str, float]:
    """The per-host intervals for this run: The Muse's depends on whether you have its key."""
    if muse_key:
        return HOST_MIN_INTERVAL_S
    return HOST_MIN_INTERVAL_S | {MUSE_HOST: MUSE_KEYLESS_INTERVAL_S}


SCRUBBED = "***"


def scrub(text: str, secrets: Sequence[str]) -> str:
    """`text` with every secret replaced by `***`, as typed and as it looks inside a URL.

    This is *redaction* of known values: whatever built the message (our code, httpx, a library
    error), a key it contains is hidden. It fails closed: a new code path that puts a URL in a
    message can't leak a key by forgetting a rule.
    """
    for secret in secrets:
        if not secret:
            continue
        for form in {secret, quote(secret, safe=""), quote(secret), quote_plus(secret)}:
            text = text.replace(form, SCRUBBED)
    return text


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
        host_intervals: Mapping[str, float] = HOST_MIN_INTERVAL_S,
        max_attempts: int = 3,
        secrets: Sequence[str] = (),
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        # sleep and clock are parameters so tests can run instantly and check the waits.
        self._client = client
        self._min_interval_s = min_interval_s
        self._host_intervals = dict(host_intervals)
        self._max_attempts = max_attempts
        self._secrets = [secret for secret in secrets if secret]
        self._sleep = sleep
        self._clock = clock
        # host -> clock() when its latest booked request may start (in the past or the future)
        self._last_request_at: dict[str, float] = {}
        # Guards _last_request_at. Held only to book a slot, never while sleeping or sending, so
        # threads on other hosts never wait for each other. httpx.Client is thread-safe itself.
        self._lock = threading.Lock()

    def get_json(
        self,
        url: str,
        params: Params | None = None,
        *,
        budget: CallBudget | None = None,
        headers: Mapping[str, str] | None = None,
    ) -> Any:
        """GET `url` and return the parsed JSON body. Raises SourceError when it can't, and
        BudgetSpent (before sending) when `budget` has no calls left. `headers` are extra request
        headers (an API key sent as `Authorization`; Himalayas)."""
        return self._request("GET", url, params=params, budget=budget, headers=headers)

    def post_json(self, url: str, body: Any, *, budget: CallBudget | None = None) -> Any:
        """POST `body` as JSON and return the parsed JSON reply. Only for APIs that search with
        POST (Jooble): it's a read, so retrying it is as safe as retrying a GET."""
        return self._request("POST", url, json_body=body, budget=budget)

    def _request(
        self,
        method: str,
        url: str,
        *,
        params: Params | None = None,
        json_body: Any = None,
        budget: CallBudget | None,
        headers: Mapping[str, str] | None = None,
    ) -> Any:
        for attempt in range(1, self._max_attempts + 1):
            is_last = attempt == self._max_attempts
            if budget is not None:
                budget.spend()  # every attempt is a call the quota counts, retries included
            self._wait_for_rate_limit(url)
            retry_wait: float | None = None
            try:
                with self._client.stream(
                    method, url, params=params, json=json_body, headers=headers
                ) as response:
                    if response.status_code in RETRY_STATUSES and not is_last:
                        retry_wait = self._retry_after(response) or self._backoff(attempt)
                    elif response.is_error:
                        raise self._error(
                            f"HTTP {response.status_code} {response.reason_phrase} for {url}",
                            transient=response.status_code in RETRY_STATUSES,
                        )
                    else:
                        body = self._read_capped(response, url)
            except httpx.TransportError as error:  # timeouts, refused connections, DNS, ...
                if is_last:
                    raise self._error(
                        f"{type(error).__name__} for {url}", error, transient=True
                    ) from None
                self._sleep(self._backoff(attempt))
                continue
            except (httpx.HTTPError, httpx.InvalidURL) as error:  # bad URL, redirect loop, ...
                raise self._error(f"{type(error).__name__} for {url}", error) from None

            if retry_wait is not None:
                self._sleep(retry_wait)
                continue
            try:
                return json.loads(body)
            except ValueError:
                raise self._error(f"response from {url} isn't valid JSON") from None
        raise AssertionError("unreachable: the last attempt always returns or raises")

    def _error(
        self, message: str, cause: Exception | None = None, *, transient: bool = False
    ) -> SourceError:
        """A SourceError whose message has no API key in it (see `scrub`).

        Raised `from None`: the original httpx error repeats the URL, key included, and a
        logged traceback would show it. Its type name is kept in the message instead.
        """
        error = SourceError(scrub(message, self._secrets), transient=transient)
        if cause is not None:
            log.debug("%s", scrub(f"{type(cause).__name__}: {cause}", self._secrets))
        return error

    def _read_capped(self, response: httpx.Response, url: str) -> bytes:
        too_big = self._error(f"response from {url} is larger than {MAX_RESPONSE_BYTES:,} bytes")
        declared = response.headers.get("Content-Length", "")
        if declared.isdigit() and int(declared) > MAX_RESPONSE_BYTES:
            raise too_big
        chunks: list[bytes] = []
        size = 0
        for chunk in response.iter_bytes():  # decompressed
            size += len(chunk)
            if size > MAX_RESPONSE_BYTES:
                raise too_big
            chunks.append(chunk)
        return b"".join(chunks)

    def _wait_for_rate_limit(self, url: str) -> None:
        wait = self._reserve(urlsplit(url).netloc)
        if wait > 0:
            self._sleep(wait)

    def _reserve(self, host: str) -> float:
        """Book `host`'s next request slot and return how long to wait for it.

        The slot is one interval after the last booked one (or now, if that's later). Booking
        happens under the lock, so two threads can't both read the same "last request" and send
        at once; the wait happens outside it, in the caller.
        """
        with self._lock:
            now = self._clock()
            interval = self._host_intervals.get(host, self._min_interval_s)
            last = self._last_request_at.get(host)
            start = now if last is None else max(now, last + interval)
            self._last_request_at[host] = start
            return start - now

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
