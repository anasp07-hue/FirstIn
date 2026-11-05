"""Remote OK's feed: the newest remote jobs, filtered locally, closing by age (Stage 9c)."""

from datetime import UTC, datetime

import httpx
import pytest
from sqlalchemy import Engine

from app.config import RemoteOKConfig, SearchDefaults
from app.ingest.run import process_board
from app.sources.base import Listing, SearchQuery, SourceSkipped
from app.sources.remoteok import RemoteOKSource, _repaired
from tests.sources.helpers import fake_http, load_fixture

FIXTURE = load_fixture("remoteok.json")
NOW = datetime(2026, 11, 4, tzinfo=UTC)
ANYTHING = SearchDefaults(max_age_days=None)


def source(response: httpx.Response | None = None, enabled: bool = True) -> RemoteOKSource:
    http, _ = fake_http(response or httpx.Response(200, json=FIXTURE))
    return RemoteOKSource(http, RemoteOKConfig(enabled=enabled))


def listings() -> dict[str, Listing]:
    feed = source()
    return {raw.payload["id"]: feed.normalize(raw) for raw in feed.fetch(SearchQuery(keywords=[]))}


def test_the_legal_notice_is_not_a_job() -> None:
    raws = source().fetch(SearchQuery(keywords=[]))
    assert len(raws) == 4 and all("id" in raw.payload for raw in raws)


def test_fields_are_mapped() -> None:
    job = listings()["1137614"]
    assert job.title == "Software Engineer Infrastructure"
    assert job.company == "Sodalis, Inc."
    assert job.location == "Palo Alto"
    assert job.remote is True
    assert job.url.startswith("https://remoteOK.com/remote-jobs/")
    assert job.posted_at == datetime(2026, 11, 2, 0, 0, 13, tzinfo=UTC)
    assert (job.salary_min, job.salary_max, job.salary_currency) == (185000, 215000, "USD")
    assert "<" not in job.description and job.description
    assert (job.source, job.board) == ("remoteok", "all")


def test_text_read_with_the_wrong_encoding_is_repaired() -> None:
    intern = listings()["1137677"]
    assert intern.location == "München"
    assert "Häuser" in intern.description
    assert intern.employment_type == "internship"  # from the title


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("MÃ¼nchen", "München"),
        ("donâ€™t", "don’t"),
        ("München", "München"),  # correct text is left alone
        ("naïve café", "naïve café"),
        ("Ã alone", "Ã alone"),  # looks wrong but doesn't round-trip: left alone
        ("Weâ\x80\x99re hiring â\x80\x93 now", "We’re hiring – now"),  # the Latin-1 form
    ],
)
def test_repairing_mojibake(text: str, expected: str) -> None:
    assert _repaired(text) == expected


def test_monthly_and_missing_salaries_are_dropped() -> None:
    jobs = listings()
    assert jobs["1137677"].salary_min is None  # 4000: monthly
    assert jobs["1137675"].salary_currency is None  # 0 = not given


def test_a_blank_location_is_none() -> None:
    assert listings()["1137619"].location is None


def test_it_is_not_a_full_listing_so_its_jobs_close_by_age() -> None:
    assert RemoteOKSource.full_listing is False


def test_turned_off_is_not_run() -> None:
    with pytest.raises(SourceSkipped, match="sources.remoteok.enabled"):
        source(enabled=False).fetch(SearchQuery(keywords=[]))


def test_a_failed_fetch_is_recorded_not_raised() -> None:
    result = process_board(source(httpx.Response(503)), SearchQuery(keywords=["x"]), ANYTHING, NOW)
    assert result.error and "503" in result.error and not result.ok


def test_an_unexpected_shape_is_an_error() -> None:
    result = process_board(
        source(httpx.Response(200, json={"jobs": []})), SearchQuery(keywords=["x"]), ANYTHING, NOW
    )
    assert result.error == "unexpected response shape from remoteok:all"


def test_keywords_are_matched_locally() -> None:
    result = process_board(source(), SearchQuery(keywords=["engineer"]), ANYTHING, NOW)
    assert sorted(job.external_id for job in result.matched) == ["1137614", "1137619"]


def test_a_stored_job_closes_once_it_is_older_than_max_age(engine: Engine) -> None:
    from datetime import timedelta

    from app.ingest.refresh import refresh_dashboard
    from tests.ingest.test_refresh import jobs, make_dashboard

    month = SearchDefaults(max_age_days=30)
    dashboard = make_dashboard(engine, "Eng", "software engineer")
    first = refresh_dashboard(engine, dashboard, [source()], [], month, clock=lambda: NOW)
    assert first.boards[0].counts.new == 1
    later = NOW + timedelta(days=40)  # still in the feed, but now too old
    second = refresh_dashboard(engine, dashboard, [source()], [], month, clock=lambda: later)
    assert second.boards[0].counts.closed == 1
    assert jobs(engine)[0].closed_at == later


def test_a_salary_with_only_a_maximum_keeps_it() -> None:
    payload = {**FIXTURE[2], "salary_min": 0, "salary_max": 150000}
    job = RemoteOKSource(None, RemoteOKConfig()).normalize(  # type: ignore[arg-type]
        source().fetch(SearchQuery(keywords=[]))[0].model_copy(update={"payload": payload})
    )
    assert (job.salary_min, job.salary_max, job.salary_currency) == (None, 150000, "USD")
