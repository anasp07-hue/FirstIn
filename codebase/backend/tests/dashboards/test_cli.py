"""The dashboards CLI, on a throwaway database."""

import pytest
from sqlalchemy import Engine
from sqlmodel import Session

from app.dashboards.__main__ import EXIT_FAILED, EXIT_OK, main
from app.dashboards.service import find_dashboard


def test_create_list_delete(engine: Engine, capsys: pytest.CaptureFixture[str]) -> None:
    code = main(["create", "Data jobs", "--keywords", "data engineer, , Data Engineer, ML"], engine)
    assert code == EXIT_OK
    assert 'Created "Data jobs": data engineer, ML (including similar listings)' in (
        capsys.readouterr().out
    )

    assert main(["list"], engine) == EXIT_OK
    listed = capsys.readouterr().out
    assert "keywords:  data engineer, ML" in listed
    assert "jobs:      0 open, 0 closed" in listed
    assert "refreshed: never" in listed

    assert main(["delete", "Data jobs"], engine) == EXIT_OK
    with Session(engine) as session:
        assert find_dashboard(session, "Data jobs") is None


def test_exact_turns_similar_listings_off(engine: Engine) -> None:
    main(["create", "Exact", "--keywords", "data engineer", "--exact"], engine)
    with Session(engine) as session:
        dashboard = find_dashboard(session, "Exact")
        assert dashboard is not None and dashboard.include_similar is False


def test_duplicate_name_is_an_error(engine: Engine, capsys: pytest.CaptureFixture[str]) -> None:
    main(["create", "Data", "--keywords", "x"], engine)
    assert main(["create", " Data ", "--keywords", "y"], engine) == EXIT_FAILED
    assert 'a dashboard named "Data" already exists' in capsys.readouterr().err


def test_blank_keywords_are_an_error(engine: Engine, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["create", "Data", "--keywords", " , "], engine) == EXIT_FAILED
    assert "at least one keyword" in capsys.readouterr().err


def test_deleting_an_unknown_dashboard_lists_the_real_ones(
    engine: Engine, capsys: pytest.CaptureFixture[str]
) -> None:
    main(["create", "Data", "--keywords", "x"], engine)
    assert main(["delete", "Nope"], engine) == EXIT_FAILED
    assert 'no dashboard named "Nope" (existing: "Data")' in capsys.readouterr().err
