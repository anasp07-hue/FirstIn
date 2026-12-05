import logging
from datetime import UTC, datetime
from typing import Any

import pytest

from app.config import SearchDefaults
from app.ingest.closing import can_close
from app.ingest.filters import reject_reason
from app.ingest.run import process_board
from app.sources.base import SearchQuery, SourceError
from app.sources.smartrecruiters import MAX_POSTINGS, SmartRecruitersSource
from tests.sources.helpers import load_fixture, raw_job, smartrecruiters_http

FIXTURE = load_fixture("smartrecruiters.json")
SUMMARIES: list[dict[str, Any]] = FIXTURE["postings"]["content"]
DETAILS: dict[str, dict[str, Any]] = FIXTURE["details"]
ML_ENGINEER, SRE, BACKEND, INTERN, EVALUATOR = DETAILS  # the five postings fetched in full
SOCIAL_MEDIA = "744000154404229"  # a summary only; its title doesn't say "engineer"
ENGINEER = SearchQuery(keywords=["engineer"])
ANYTHING = SearchDefaults(max_age_days=None)
NOW = datetime(2026, 10, 19, tzinfo=UTC)

source = SmartRecruitersSource(http=None, board="acme", company="Acme")  # type: ignore[arg-type]


def normalize(posting_id: str):
    return source.normalize(raw_job("smartrecruiters", DETAILS[posting_id]))


def summary(posting_id: str, title: str = "Software Engineer") -> dict[str, Any]:
    return {"id": posting_id, "name": title}


def detail_paths(requests) -> list[str]:
    return [r.url.path.rsplit("/", 1)[1] for r in requests if r.url.path.count("/") == 5]


# --- normalize --------------------------------------------------------------------------------


def test_fields_are_mapped() -> None:
    job = normalize(ML_ENGINEER)
    assert job.source == "smartrecruiters"
    assert job.external_id == "744000153813090"
    assert job.url == (
        "https://jobs.smartrecruiters.com/Wix2/744000153813090-machine-learning-engineer-"
    )
    assert job.title == "Machine learning Engineer"
    assert job.company == "Acme"
    assert job.employment_type == "full-time"
    assert job.posted_at == datetime(2026, 10, 6, 16, 16, 39, 596000, tzinfo=UTC)
    assert (job.salary_min, job.salary_max, job.salary_currency) == (None, None, None)


def test_blank_location_parts_are_dropped() -> None:
    assert normalize(ML_ENGINEER).location == "Vancouver, Canada"  # "Vancouver, , Canada"


@pytest.mark.parametrize(
    ("posting_id", "remote"),
    [(SRE, True), (BACKEND, True), (ML_ENGINEER, False)],
    ids=["remote-city", "remote-flag", "hybrid"],
)
def test_remote_comes_from_the_flag(posting_id: str, remote: bool) -> None:
    assert normalize(posting_id).remote is remote


def test_type_of_employment_decides_the_job_type() -> None:
    assert normalize(INTERN).employment_type == "internship"
    assert normalize(EVALUATOR).employment_type == "contract"  # typeOfEmployment "Contract"


def test_description_joins_the_sections_with_their_titles_as_plain_text() -> None:
    text = normalize(SRE).description
    assert text.startswith("Job Description\n\nWe are seeking a Site Reliability Engineer")
    assert "\n\nQualifications\n\n" in text and "\n\nAdditional Information\n\n" in text
    assert "<" not in text and "&amp;" not in text


def test_the_company_blurb_is_left_out() -> None:
    blurb = DETAILS[INTERN]["jobAd"]["sections"]["companyDescription"]["text"]
    assert blurb  # ServiceNow's posting has one
    assert "Company Description" not in normalize(INTERN).description


def test_empty_sections_and_sections_without_text_are_skipped() -> None:
    text = normalize(BACKEND).description  # qualifications and additionalInformation are empty
    assert "Qualifications" not in text and "Additional Information" not in text


def test_summary_id_and_full_posting_id_agree() -> None:
    # If they didn't, every fetched job would look missing from the listing and close.
    for item in SUMMARIES:
        if item["id"] in DETAILS:
            listed_id = source.external_id(raw_job("smartrecruiters", item))
            assert listed_id == normalize(item["id"]).external_id


def test_a_summary_alone_cannot_be_normalized() -> None:
    with pytest.raises(ValueError):
        source.normalize(raw_job("smartrecruiters", SUMMARIES[0]))


# --- fetch: two phases ------------------------------------------------------------------------


def test_only_titles_with_a_keyword_are_fetched_in_full() -> None:
    http, requests = smartrecruiters_http(SUMMARIES, DETAILS)
    raws = SmartRecruitersSource(http, "acme", "Acme").fetch(ENGINEER)

    assert sorted(detail_paths(requests)) == sorted([ML_ENGINEER, SRE, BACKEND, INTERN])
    listed_only = {raw.payload["id"] for raw in raws if raw.listed_only}
    assert listed_only == {EVALUATOR, SOCIAL_MEDIA}
    assert len(raws) == len(SUMMARIES)  # every posting comes back, so none is closed


def test_the_first_request_asks_for_the_biggest_page() -> None:
    http, requests = smartrecruiters_http(SUMMARIES, DETAILS)
    SmartRecruitersSource(http, "acme", "Acme").fetch(ENGINEER)
    assert requests[0].url.params["limit"] == "100" and requests[0].url.params["offset"] == "0"


def test_the_runner_stores_matches_and_reads_every_id() -> None:
    http, _ = smartrecruiters_http(SUMMARIES, DETAILS)
    result = process_board(SmartRecruitersSource(http, "acme", "Acme"), ENGINEER, ANYTHING, NOW)

    assert result.error is None
    assert (result.fetched, result.listed_only, result.skipped, result.kept) == (6, 2, 0, 4)
    assert result.seen_ids == {item["id"] for item in SUMMARIES}
    assert can_close(result) is None


def test_details_past_the_cap_come_back_by_id_only(caplog: pytest.LogCaptureFixture) -> None:
    http, requests = smartrecruiters_http(SUMMARIES, DETAILS)
    with caplog.at_level(logging.WARNING):
        raws = SmartRecruitersSource(http, "acme", "Acme", max_details=2).fetch(ENGINEER)

    assert len(detail_paths(requests)) == 2
    assert sum(raw.listed_only for raw in raws) == 4
    assert "4 titles match; fetching the first 2 in full" in caplog.text


def test_a_failed_detail_is_skipped_but_stays_listed(caplog: pytest.LogCaptureFixture) -> None:
    details = {k: v for k, v in DETAILS.items() if k != SRE}  # SRE's detail is a 404
    http, _ = smartrecruiters_http(SUMMARIES, details)
    with caplog.at_level(logging.WARNING):
        result = process_board(SmartRecruitersSource(http, "acme", "Acme"), ENGINEER, ANYTHING, NOW)

    assert result.error is None
    assert (result.skipped, result.kept, result.listed_only) == (1, 3, 2)
    assert SRE in result.seen_ids  # so it isn't closed
    assert f"couldn't fetch posting {SRE}" in caplog.text


def test_every_detail_failing_skips_those_jobs_but_the_board_still_closes() -> None:
    # One posting closing between the two phases mustn't fail the board: closing needs only the
    # summaries, which all came back.
    http, _ = smartrecruiters_http(SUMMARIES, {})
    result = process_board(SmartRecruitersSource(http, "acme", "Acme"), ENGINEER, ANYTHING, NOW)
    assert result.error is None and result.skipped == 4
    assert can_close(result) is None


def test_excluded_words_are_not_fetched_in_full() -> None:
    http, requests = smartrecruiters_http(SUMMARIES, DETAILS)
    query = SearchQuery(keywords=["engineer"], exclude_keywords=["senior"])
    SmartRecruitersSource(http, "acme", "Acme").fetch(query)
    assert BACKEND not in detail_paths(requests)  # "Senior Backend Engineer - Export"
    assert len(detail_paths(requests)) == 3


@pytest.mark.parametrize("title", ["Data Engineer", "Senior Data Engineer", "Engineering Manager"])
def test_the_prefilter_never_skips_a_job_the_filters_would_keep(title: str) -> None:
    query = SearchQuery(keywords=["data engineer", "manager"], exclude_keywords=["senior"])
    search = SearchDefaults(max_age_days=None, exclude_keywords=["senior"])
    http, _ = smartrecruiters_http([summary("1", title)], {})
    fetched = not SmartRecruitersSource(http, "acme", "Acme").fetch(query)[0].listed_only
    detail = DETAILS[ML_ENGINEER] | {"id": "1", "name": title}
    kept = (
        reject_reason(
            source.normalize(raw_job("smartrecruiters", detail)), query.keywords, search, NOW
        )
        is None
    )
    assert fetched == kept


def test_the_cap_keeps_the_newest_postings() -> None:
    summaries = [
        summary("1") | {"releasedDate": "2026-10-01T00:00:00.000Z"},
        summary("2") | {"releasedDate": "2026-10-15T00:00:00.000Z"},
        summary("3") | {"releasedDate": "2026-09-01T00:00:00.000Z"},
    ]
    http, requests = smartrecruiters_http(summaries, {})
    SmartRecruitersSource(http, "acme", "Acme", max_details=2).fetch(ENGINEER)
    assert detail_paths(requests) == ["2", "1"]


def test_no_matching_title_needs_no_detail_requests() -> None:
    http, requests = smartrecruiters_http(SUMMARIES, {})
    raws = SmartRecruitersSource(http, "acme", "Acme").fetch(SearchQuery(keywords=["chef"]))
    assert len(requests) == 1 and all(raw.listed_only for raw in raws)


def test_a_detail_with_another_id_counts_as_failed() -> None:
    swapped = dict(DETAILS) | {ML_ENGINEER: DETAILS[SRE]}
    http, _ = smartrecruiters_http(SUMMARIES, swapped)
    result = process_board(SmartRecruitersSource(http, "acme", "Acme"), ENGINEER, ANYTHING, NOW)
    assert result.skipped == 1 and ML_ENGINEER not in {job.external_id for job in result.matched}


def test_an_id_that_is_not_plain_is_never_put_in_a_url(caplog: pytest.LogCaptureFixture) -> None:
    summaries = [summary("../../admin"), summary("42")]
    http, requests = smartrecruiters_http(summaries, {"42": {"id": "42"}})
    with caplog.at_level(logging.WARNING):
        raws = SmartRecruitersSource(http, "acme", "Acme").fetch(ENGINEER)
    assert detail_paths(requests) == ["42"]
    assert [raw.listed_only for raw in raws] == [True, False]
    assert "'../../admin' isn't a plain id" in caplog.text


# --- fetch: paging ----------------------------------------------------------------------------


def test_pages_are_read_until_total_found() -> None:
    summaries = [summary(str(n), "Chef") for n in range(250)]
    http, requests = smartrecruiters_http(summaries, {})
    raws = SmartRecruitersSource(http, "acme", "Acme").fetch(ENGINEER)
    assert [r.url.params["offset"] for r in requests] == ["0", "100", "200"]
    assert len(raws) == 250


def test_a_listing_that_changes_while_paging_fails_the_board() -> None:
    # Page 2 repeats a posting from page 1: something was removed mid-way, so one was missed.
    summaries = [summary(str(n % 150), "Chef") for n in range(200)]
    http, _ = smartrecruiters_http(summaries, {})
    with pytest.raises(SourceError, match="listing changed while it was read"):
        SmartRecruitersSource(http, "acme", "Acme").fetch(ENGINEER)


def test_fewer_postings_than_total_found_fails_the_board() -> None:
    http, _ = smartrecruiters_http([summary("1")], {"1": {"id": "1"}}, total=3)
    with pytest.raises(SourceError, match="1 distinct postings, 3 expected"):
        SmartRecruitersSource(http, "acme", "Acme").fetch(ENGINEER)


def test_too_many_postings_fail_fast() -> None:
    http, requests = smartrecruiters_http([summary("1")], {}, total=MAX_POSTINGS + 1)
    with pytest.raises(SourceError, match="too many"):
        SmartRecruitersSource(http, "acme", "Acme").fetch(ENGINEER)
    assert len(requests) == 1


def test_an_unknown_company_returns_nothing_and_says_so(caplog: pytest.LogCaptureFixture) -> None:
    http, _ = smartrecruiters_http([], {})
    with caplog.at_level(logging.WARNING):
        result = process_board(SmartRecruitersSource(http, "acme", "Acme"), ENGINEER, ANYTHING, NOW)
    assert result.error is None and result.fetched == 0
    assert can_close(result) == "board returned no jobs"  # so a typo never closes anything
    assert "smartrecruiters:acme has no postings" in caplog.text


def test_an_unexpected_response_shape_is_a_source_error() -> None:
    http, _ = smartrecruiters_http([], {})
    http.get_json = lambda url, params=None: {"jobs": []}  # type: ignore[method-assign]
    with pytest.raises(SourceError, match="unexpected response shape"):
        SmartRecruitersSource(http, "acme", "Acme").fetch(ENGINEER)


# --- paging stops at max_age_days (ADR 0033) ----------------------------------------------------


def dated(posting_id: str, days_old: float) -> dict[str, Any]:
    released = NOW.timestamp() - days_old * 86_400
    iso = datetime.fromtimestamp(released, UTC).isoformat().replace("+00:00", "Z")
    return summary(posting_id, "Chef") | {"releasedDate": iso}


def windowed(http) -> SmartRecruitersSource:
    return SmartRecruitersSource(http, "acme", "Acme", max_age_days=30, clock=lambda: NOW)


def test_paging_stops_at_the_first_page_reaching_old_postings() -> None:
    # Newest first: 150 from the last month, then 350 from years ago (an abandoned board).
    summaries = [dated(str(n), n / 10) for n in range(150)]
    summaries += [dated(str(n), 3000) for n in range(150, 500)]
    http, requests = smartrecruiters_http(summaries, {})
    raws = windowed(http).fetch(ENGINEER)
    assert [r.url.params["offset"] for r in requests] == ["0", "100"]  # not 5 pages
    assert len(raws) == 150  # the old half of page 2 is dropped too


def test_an_abandoned_board_costs_one_request() -> None:
    http, requests = smartrecruiters_http([dated(str(n), 3000) for n in range(1663)], {})
    assert windowed(http).fetch(ENGINEER) == []
    assert len(requests) == 1


def test_old_postings_are_dropped_wherever_the_paging_stopped() -> None:
    # A posting crossing the cutoff closes once and stays closed: it doesn't depend on whether
    # it happened to share a page with newer ones.
    http, _ = smartrecruiters_http([dated("new", 1), dated("old", 31)], {})
    assert [r.payload["id"] for r in windowed(http).fetch(ENGINEER)] == ["new"]


def test_undated_postings_count_as_new() -> None:
    summaries = [summary(str(n), "Chef") for n in range(150)]  # no releasedDate
    http, requests = smartrecruiters_http(summaries, {})
    assert len(windowed(http).fetch(ENGINEER)) == 150
    assert len(requests) == 2


def test_a_repeated_id_in_a_read_stopped_early_fails_the_board() -> None:
    summaries = [dated(str(n % 100), n / 10) for n in range(150)]  # page 2 repeats page 1
    summaries += [dated(str(n), 3000) for n in range(150, 300)]
    http, _ = smartrecruiters_http(summaries, {})
    with pytest.raises(SourceError, match="listing changed while it was read"):
        windowed(http).fetch(ENGINEER)


def test_a_board_read_stopped_early_can_still_close_jobs() -> None:
    http, _ = smartrecruiters_http(
        [dated("1", 1)] + [dated(str(n), 3000) for n in range(2, 200)], {}
    )
    result = process_board(windowed(http), ENGINEER, ANYTHING, NOW)
    assert can_close(result) is None


def test_postings_out_of_date_order_are_all_read(caplog: pytest.LogCaptureFixture) -> None:
    # If the API ever stopped sorting newest first, an early stop could miss new postings. A
    # page read out of order turns the early stop off (unread pages can't be checked).
    summaries = [dated(str(n), 3000) for n in range(50)] + [dated("fresh", 1)]
    summaries += [dated(str(n), 3000) for n in range(51, 250)]
    http, requests = smartrecruiters_http(summaries, {})
    with caplog.at_level(logging.WARNING):
        raws = windowed(http).fetch(ENGINEER)
    assert [r.payload["id"] for r in raws] == ["fresh"]
    assert len(requests) == 3
    assert "aren't newest first" in caplog.text
