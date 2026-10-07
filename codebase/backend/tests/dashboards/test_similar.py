"""LLM-suggested similar titles: one call per keyword, cleaned, cached, editable, and searched."""

from sqlalchemy import Engine
from sqlmodel import Session, select

from app.config import SearchDefaults
from app.dashboards.similar import SimilarTitleFinder, clean_titles, set_titles, stored_titles
from app.ingest.refresh import refresh_dashboard
from app.models import SimilarTitle
from tests.fakes import FakeProvider
from tests.ingest.test_refresh import NOW, FakeSource, make_dashboard, posting

ANYTHING = SearchDefaults(max_age_days=None)


def suggests(*titles: str) -> FakeProvider:
    return FakeProvider(replies={"similar_titles": {"titles": list(titles)}})


def finder(engine: Engine, llm: FakeProvider) -> SimilarTitleFinder:
    return SimilarTitleFinder(engine, llm, clock=lambda: NOW)


def test_suggestions_are_cleaned() -> None:
    titles = [
        "Backend Engineer",
        "  full   stack engineer. ",
        "Engineer",  # one word would match nearly every job
        "Software Engineer",  # the keyword itself
        "backend engineer",  # a repeat
        "Principal Distinguished Senior Staff Software Engineer",  # six words
        "Engineer <script>",
        "C++ Developer",
    ]
    assert clean_titles("software engineer", titles) == [
        "Backend Engineer",
        "full stack engineer",
        "C++ Developer",
    ]
    assert len(clean_titles("x", [f"Role Number {i}" for i in range(20)])) == 8


def test_one_call_per_keyword_then_the_cache(engine: Engine) -> None:
    llm = suggests("Backend Engineer", "Platform Engineer")
    titles = finder(engine, llm)(["Software Engineer"])
    assert titles == ["Backend Engineer", "Platform Engineer"]
    again = finder(engine, llm)(["software  engineer"])  # same keyword, other spelling
    assert again == titles
    assert len(llm.prompts) == 1
    purpose, _, user = llm.prompts[0]
    assert (purpose, user) == ("similar_titles", "Search term: Software Engineer")


def test_an_edited_list_is_kept_and_never_regenerated(engine: Engine) -> None:
    llm = suggests("Backend Engineer", "Sales Engineer")
    finder(engine, llm)(["software engineer"])
    with Session(engine) as session:
        assert set_titles(session, "Software Engineer", ["Backend Engineer"], NOW) == [
            "Backend Engineer"
        ]
        row = session.exec(select(SimilarTitle)).one()
        assert row.edited and row.titles == ["Backend Engineer"]
    assert finder(engine, llm)(["software engineer"]) == ["Backend Engineer"]
    assert len(llm.prompts) == 1


def test_editing_before_any_suggestion_creates_the_list(engine: Engine) -> None:
    with Session(engine) as session:
        set_titles(session, "data engineer", ["Analytics Engineer"], NOW)
        assert stored_titles(session, ["Data Engineer"]) == {
            "data engineer": ["Analytics Engineer"]
        }


def test_an_edit_made_while_the_model_answers_wins(engine: Engine) -> None:
    class EditsMeanwhile(FakeProvider):
        def generate_json(self, *args: object, **kwargs: object) -> object:  # type: ignore[override]
            with Session(engine) as session:
                set_titles(session, "software engineer", ["Backend Engineer"], NOW)
            return super().generate_json(*args, **kwargs)  # type: ignore[arg-type]

    llm = EditsMeanwhile(replies={"similar_titles": {"titles": ["Sales Engineer"]}})
    assert finder(engine, llm)(["software engineer"]) == ["Backend Engineer"]


def test_a_failing_finder_does_not_stop_the_refresh(engine: Engine) -> None:
    def broken(_: list[str]) -> list[str]:
        raise RuntimeError("database is locked")

    dashboard_id = make_dashboard(engine, "Eng", "software engineer")
    source = FakeSource("greenhouse", "acme", "Acme", [posting("1", "Software Engineer")])
    report = refresh_dashboard(engine, dashboard_id, [source], [], ANYTHING, similar=broken)
    assert report.keywords == ["software engineer"] and report.boards_ok == 1


def test_an_unreachable_model_saves_nothing_and_stops(engine: Engine) -> None:
    llm = FakeProvider()  # no canned reply: raises LLMError
    find = finder(engine, llm)
    assert find(["software engineer", "data engineer"]) == []
    assert len(llm.prompts) == 1 and find.problem
    with Session(engine) as session:
        assert session.exec(select(SimilarTitle)).all() == []


def test_a_refresh_searches_the_suggestions_only_with_include_similar(engine: Engine) -> None:
    source = FakeSource(
        "greenhouse",
        "acme",
        "Acme",
        [posting("1", "Software Engineer"), posting("2", "Backend Engineer")],
    )
    llm = suggests("Backend Engineer")
    similar_id = make_dashboard(engine, "Similar", "software engineer")
    exact_id = make_dashboard(engine, "Exact", "software engineer", include_similar=False)

    report = refresh_dashboard(
        engine, similar_id, [source], [], ANYTHING, similar=finder(engine, llm)
    )
    assert report.keywords == ["software engineer", "Backend Engineer"]
    assert sum(board.counts.added for board in report.boards) == 2

    report = refresh_dashboard(
        engine, exact_id, [source], [], ANYTHING, similar=finder(engine, llm)
    )
    assert report.keywords == ["software engineer"]
    assert sum(board.counts.added for board in report.boards) == 1


def test_suggestions_repeating_a_keyword_group_term_are_searched_once(engine: Engine) -> None:
    llm = suggests("Software Developer", "Backend Engineer")
    dashboard_id = make_dashboard(engine, "Eng", "software engineer")
    groups = [["software engineer", "software developer"]]
    report = refresh_dashboard(
        engine, dashboard_id, [], groups, ANYTHING, similar=finder(engine, llm)
    )
    assert report.keywords == ["software engineer", "software developer", "Backend Engineer"]
