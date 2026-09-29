"""The FR-7 close rule: only a trustworthy full listing closes jobs, and time never does."""

from datetime import UTC, datetime, timedelta

import pytest

from app.ingest.closing import can_close, job_closed_at, plan_board
from app.ingest.run import BoardResult

NOW = datetime(2026, 9, 27, 12, 0, tzinfo=UTC)


def result(**changes: object) -> BoardResult:
    defaults: dict[str, object] = {
        "label": "greenhouse:acme",
        "full_listing": True,
        "seen_ids": {"1"},
    }
    return BoardResult(**(defaults | changes))  # type: ignore[arg-type]


def test_a_clean_full_listing_can_close() -> None:
    assert can_close(result()) is None


@pytest.mark.parametrize(
    ("changes", "reason"),
    [
        ({"full_listing": False}, "search results"),
        ({"error": "HTTP 500"}, "fetch failed"),
        ({"unknown_ids": 1}, "no readable id"),
        ({"seen_ids": set()}, "no jobs"),
    ],
)
def test_untrustworthy_fetches_cannot_close(changes: dict, reason: str) -> None:
    assert reason in (can_close(result(**changes)) or "")


def test_skipped_jobs_with_a_readable_id_do_not_block_closing() -> None:
    # A broken job is left out, but its id is known, so the rest of the board can still close.
    assert can_close(result(skipped=2)) is None


def test_missing_jobs_close_and_returning_jobs_reopen() -> None:
    plan = plan_board(
        open_ids={"1", "2"}, closed_ids={"3", "4"}, seen_ids={"1", "3"}, closing_allowed=True
    )
    assert plan.close == {"2"}
    assert plan.reopen == {"3"}


def test_nothing_closes_when_closing_is_not_allowed_but_jobs_still_reopen() -> None:
    plan = plan_board(open_ids={"1", "2"}, closed_ids={"3"}, seen_ids={"3"}, closing_allowed=False)
    assert plan.close == set()
    assert plan.reopen == {"3"}


def test_a_job_is_open_while_any_link_is_open() -> None:
    assert job_closed_at([None, NOW]) is None
    assert job_closed_at([None]) is None


def test_a_job_closes_with_its_last_link() -> None:
    later = NOW + timedelta(days=2)
    assert job_closed_at([NOW, later]) == later


def test_a_job_with_no_links_counts_as_open() -> None:
    assert job_closed_at([]) is None
