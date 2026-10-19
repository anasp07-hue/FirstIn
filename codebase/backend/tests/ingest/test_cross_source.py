"""Stage 9a sources through a real refresh: dedupe across sources, and SmartRecruiters' two-phase
fetch (ADR 0025) storing only full postings while every listed id keeps its job open."""

from typing import Any

import httpx
from sqlalchemy import Engine

from app.sources.smartrecruiters import SmartRecruitersSource
from app.sources.workable import WorkableSource
from tests.ingest.test_refresh import (
    FakeSource,
    counts,
    jobs,
    links,
    make_dashboard,
    posting,
    refresh,
)
from tests.sources.helpers import fake_http, load_fixture, smartrecruiters_http

SR = load_fixture("smartrecruiters.json")
SUMMARIES: list[dict[str, Any]] = SR["postings"]["content"]
DETAILS: dict[str, dict[str, Any]] = SR["details"]
ML_ENGINEER = "744000153813090"  # "Machine learning Engineer", Vancouver, Canada
SOCIAL_MEDIA = "744000154404229"  # "Social Media Manager", summary only
WORKABLE = load_fixture("workable.json")


def smartrecruiters(summaries: list[dict[str, Any]] = SUMMARIES) -> SmartRecruitersSource:
    http, _ = smartrecruiters_http(summaries, DETAILS | {SOCIAL_MEDIA: _social_media()})
    return SmartRecruitersSource(http, "acme", "Wix")


def _social_media() -> dict[str, Any]:
    detail = dict(DETAILS[ML_ENGINEER])
    summary = next(s for s in SUMMARIES if s["id"] == SOCIAL_MEDIA)
    return detail | {"id": SOCIAL_MEDIA, "name": summary["name"], "postingUrl": "https://x.test/sm"}


def test_the_same_job_on_smartrecruiters_and_greenhouse_is_one_job(engine: Engine) -> None:
    greenhouse = FakeSource(
        "greenhouse",
        "wix",
        "Wix",
        [posting("gh-1", "Machine Learning Engineer", location="Vancouver, Canada")],
    )
    dashboard = make_dashboard(engine, "ML", "machine learning engineer")

    refresh(engine, dashboard, [smartrecruiters(), greenhouse])
    assert counts(engine) == {"job": 1, "job_source_link": 2, "dashboard_job": 1}

    refresh(engine, dashboard, [smartrecruiters(), greenhouse])  # again: nothing new
    assert counts(engine) == {"job": 1, "job_source_link": 2, "dashboard_job": 1}


def test_the_same_job_on_workable_and_lever_is_one_job(engine: Engine) -> None:
    http, _ = fake_http(httpx.Response(200, json=WORKABLE))
    workable = WorkableSource(http, "huggingface", "Hugging Face")
    lever = FakeSource(
        "lever",
        "hf",
        "Hugging Face",
        [
            posting(
                "lv-1",
                "Open-Source Machine Learning Engineer - US Remote",
                location="New York, New York, United States",
            )
        ],
    )
    dashboard = make_dashboard(engine, "ML", "machine learning engineer")

    refresh(engine, dashboard, [workable, lever])
    refresh(engine, dashboard, [workable, lever])

    assert counts(engine) == {"job": 1, "job_source_link": 2, "dashboard_job": 1}


def test_ids_listed_without_details_keep_jobs_open_and_closing_still_works(
    engine: Engine,
) -> None:
    engineers = make_dashboard(engine, "Engineers", "engineer")
    managers = make_dashboard(engine, "Managers", "manager")

    refresh(engine, engineers, [smartrecruiters()])
    stored = {job.title for job in jobs(engine)}
    assert len(stored) == 4 and "Social Media Manager" not in stored  # summaries aren't stored

    # The managers refresh fetches only Social Media Manager in full; the engineers' jobs are
    # listed by id only, so they stay open and aren't touched.
    report = refresh(engine, managers, [smartrecruiters()])
    assert report.boards[0].counts.closed == 0
    assert all(link.closed_at is None for link in links(engine).values())
    assert counts(engine)["job"] == 5

    # Once ML Engineer leaves the listing, any dashboard's refresh closes it.
    without = [s for s in SUMMARIES if s["id"] != ML_ENGINEER]
    refresh(engine, managers, [smartrecruiters(without)])
    assert links(engine)[f"smartrecruiters:{ML_ENGINEER}"].closed_at is not None
