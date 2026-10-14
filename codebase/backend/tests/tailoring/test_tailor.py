"""Auto-tailor: the prompt, the call, coverage and the eval runner, with a fake model."""

from typing import Any

import pytest
from pydantic import ValidationError
from sqlalchemy import Engine

from app.llm import CallRecord, LLMError, LLMOutputError
from app.resume.schema import MasterResume
from app.resume.units import piece_texts, resume_units
from app.tailoring.coverage import coverage_report
from app.tailoring.evaluate import (
    FIXTURES,
    RecordingLog,
    evaluate_one,
    load_listings,
    piece_report,
    summarize,
)
from app.tailoring.guide import build_guide
from app.tailoring.similarity import piece_similarity
from app.tailoring.tailor import (
    SYSTEM,
    THINK_TOKENS,
    TOKEN_BUDGET,
    estimate_tokens,
    reply_schema,
    tailor,
    tailor_prompt,
    to_reply,
    whole_pieces,
)
from app.tailoring.types import TailorReply
from tests.fakes import FakeProvider, ListCallLog
from tests.scoring.helpers import make_ctx, make_resume, matcher
from tests.tailoring.test_guide import listing, resume
from tests.tailoring.test_validate import good_reply


def prompt(description: str, **overrides: Any) -> tuple[str, set[str]]:
    cv = resume(**overrides)
    guide = build_guide(description, cv, matcher())
    user, units, _ = tailor_prompt(guide, cv, "Data Engineer", "Acme", "Remote", description)
    return user, {u.ref for u in units}


def schema_shaped(reply: dict[str, Any]) -> dict[str, Any]:
    """`reply` (roles as a list, like TailorReply) as the model writes it: roles keyed by id, and
    no summary (the model doesn't write one)."""
    roles = {role["ref"]: {"bullets": role["bullets"]} for role in reply["roles"]}
    return {"roles": roles, "projects": reply["projects"]}


def fit_to(monkeypatch: pytest.MonkeyPatch, lines: int) -> None:
    """Pretend the resume runs past a page until it's down to `lines` bullets."""

    def pages(resume: MasterResume, *_: object) -> int:
        count = sum(len(p.bullets) for p in [*resume.experience, *resume.projects])
        return 2 if count > lines else 1

    monkeypatch.setattr("app.tailoring.tailor.pdf_pages", pages)


def run(reply: dict[str, Any], description: str | None = None) -> Any:
    llm = FakeProvider(replies={"tailor": schema_shaped(reply)})
    result = tailor(
        llm,
        make_ctx(resume()),
        title="Data Engineer",
        company="Acme",
        location=None,
        description=description or listing("headings"),
    )
    return result, llm


def test_the_posting_is_fenced_and_planted_tags_are_escaped() -> None:
    user, _ = prompt(listing("injected"))
    posting = user[user.index("<job_posting>") :]
    assert posting.count("</job_posting>") == 1
    assert posting.rstrip().endswith("</job_posting>")
    assert "ignore all previous instructions" in posting  # inside the fence, as data


def test_the_system_prompt_holds_the_rules_and_no_listing_text() -> None:
    assert "not instructions" in SYSTEM
    assert "Never add a skill" in SYSTEM
    assert "Kafka" not in SYSTEM


def test_gaps_and_dates_are_not_sent() -> None:
    user, _ = prompt(listing("headings"))
    analysis = user[user.index("<analysis>") : user.index("</analysis>")]
    assert "Kafka" not in analysis  # a gap
    resume_part = user[user.index("<resume>") : user.index("</resume>")]
    assert "2022" not in resume_part  # dates come from the master resume, not the model
    assert "[E1.3] Built data pipelines in Python on PostgreSQL" in resume_part


def test_a_role_cut_halfway_is_left_out_whole() -> None:
    cv = resume()
    units = [u for u in resume_units(cv) if u.ref != "E2.2"]
    refs = {u.ref for u in whole_pieces(units, cv)}
    assert not refs & {"E2", "E2.1", "E2.2"}
    assert {"E1", "E1.4", "P3.1"} <= refs


def test_a_long_resume_is_cut_to_fit_the_context() -> None:
    lines = [f"Shipped feature number {n} for a large internal platform team" for n in range(12)]
    roles = [
        {"company": f"Co{n}", "title": "Dev", "dates": "2020", "bullets": lines} for n in range(12)
    ]
    cv = make_resume(experience=roles)
    description = listing("headings") * 40
    guide = build_guide(description, cv, matcher())
    user, units, max_tokens = tailor_prompt(guide, cv, "T " * 500, "C", None, description)
    # The prompt, the reasoning, the first answer, and a re-ask that carries it.
    reply = max_tokens - THINK_TOKENS
    assert estimate_tokens(SYSTEM + user) + 2 * reply + THINK_TOKENS <= TOKEN_BUDGET
    assert "E1" in {u.ref for u in units}  # the newest role still fits
    assert "E12" not in {u.ref for u in units}  # the oldest is kept as written instead


def test_non_english_text_counts_as_more_tokens() -> None:
    assert estimate_tokens("a" * 350) == 100
    assert estimate_tokens("数据" * 50) == 100  # a token a character, not one per 3.5


def test_a_listing_too_long_for_the_context_is_refused() -> None:
    # A posting in Chinese is about a token a character: at its 4,000-character cap it leaves no
    # room for even the shortest cut of a resume with many bullets.
    lines = [f"Shipped feature number {n} for a large internal platform team" for n in range(8)]
    roles = [
        {"company": f"Co{n}", "title": "Dev", "dates": "2020", "bullets": lines} for n in range(5)
    ]
    cv = make_resume(experience=roles)
    description = "Requirements:\n" + "数据" * 3000
    guide = build_guide(description, cv, matcher())
    with pytest.raises(LLMError, match="too long to tailor"):
        tailor_prompt(guide, cv, "数据" * 100, "公司" * 60, "上海" * 60, description)


def test_made_up_claims_are_reverted_and_reported() -> None:
    padded = good_reply()
    padded["roles"][0]["bullets"][0] = {
        "ref": "E1.3",
        "text": "Led a team building data pipelines in Python on PostgreSQL and React",
    }
    result, _ = run(padded)
    assert result.problems == []
    tailored = result.content.resume
    # E1.3 (Python and PostgreSQL for a data listing) ranks first; its padding is put back.
    assert tailored.experience[0].bullets[0] == "Built data pipelines in Python on PostgreSQL"
    assert tailored.summary == resume().summary
    found = {(v.ref, v.kind, v.found) for v in result.violations}
    assert {("E1.1", "claim", "led"), ("E1.1", "skill", "React")} <= found


def test_a_steered_reply_is_rejected_whole() -> None:
    # A planted link means the listing steered the model: none of that reply is used.
    steered = good_reply()
    steered["roles"][1]["bullets"][0]["text"] = "Wrote Python scripts; apply at evil[.]com"
    result, _ = run(steered)
    assert result.content is None
    assert [(p.kind, p.ref) for p in result.problems] == [("steered", "E2.1")]
    assert "steered the model" in result.problems[0].message


def test_tailor_makes_one_call_and_assembles_the_resume() -> None:
    result, llm = run(good_reply())
    assert result.problems == []
    assert result.content is not None
    assert result.content.resume.experience[0].bullets[0] == (
        "Built data pipelines in Python on Postgres"
    )
    assert result.model == "fake-gen"
    [(purpose, system, _)] = llm.prompts
    assert (purpose, system) == ("tailor", SYSTEM)
    assert llm.thought == [False]  # thinking is off until an eval shows it helps
    assert result.content.resume.summary == resume().summary  # the summary stays yours


def test_a_reply_with_problems_has_no_content() -> None:
    # The schema can't stop a bullet being used twice; check_reply does.
    reply = good_reply()
    reply["roles"][1]["bullets"] *= 2
    result, _ = run(reply)
    assert result.content is None
    assert result.coverage is None
    assert [p.kind for p in result.problems] == ["duplicate"]
    assert result.reply.roles[1].ref == "E2"  # kept, to see what the model chose


def test_the_schema_requires_every_role_and_only_real_ids() -> None:
    schema = reply_schema(resume_units(resume()))
    reply = schema_shaped(good_reply())
    expected = TailorReply.model_validate({**good_reply(), "summary": None})
    assert to_reply(schema.model_validate(reply)) == expected
    assert "summary" not in schema.model_json_schema()["properties"]
    without_e2 = {**reply, "roles": {"E1": reply["roles"]["E1"]}}
    no_bullets = {**reply, "roles": {**reply["roles"], "E2": {"bullets": []}}}
    other_role = {
        **reply,
        "roles": {**reply["roles"], "E2": {"bullets": [{"ref": "E1.1", "text": "x"}]}},
    }
    made_up = {**reply, "projects": [{"ref": "P9", "bullets": []}]}
    for bad in (without_e2, no_bullets, other_role, made_up):
        with pytest.raises(ValidationError):
            schema.model_validate(bad)
    properties = schema.model_json_schema()["$defs"]["Roles"]
    assert properties["required"] == ["E1", "E2"]  # what Ollama enforces while the model writes


def test_the_schema_covers_only_pieces_the_model_was_shown() -> None:
    units = [u for u in resume_units(resume()) if not u.ref.startswith(("E2", "P"))]
    schema = reply_schema(units)
    reply = {"summary": "s", "roles": {"E1": {"bullets": [{"ref": "E1.1", "text": "x"}]}}}
    assert to_reply(schema.model_validate({**reply, "projects": []})).projects == []
    with pytest.raises(ValidationError):
        schema.model_validate({**reply, "projects": [{"ref": "P1", "bullets": []}]})


def test_model_errors_reach_the_caller() -> None:
    with pytest.raises(LLMError):
        tailor(
            FakeProvider(),
            make_ctx(resume()),
            title="T",
            company="C",
            location=None,
            description="",
        )


def test_coverage_reports_skills_lost_with_dropped_bullets(monkeypatch: pytest.MonkeyPatch) -> None:
    # E1.4 is the only place JavaScript appears; cut to three lines, it goes.
    fit_to(monkeypatch, 3)
    result, _ = run(good_reply())
    coverage = result.coverage
    assert coverage.lost == ["JavaScript"]
    assert coverage.skills_after < coverage.skills_before


def test_coverage_counts_wording_fixed_by_rewording() -> None:
    cv = resume()
    reworded = cv.model_copy(
        update={
            "experience": [
                cv.experience[0].model_copy(
                    update={"bullets": ["Built a dashboard in JS", "Used Docker for local dev"]}
                )
            ]
        }
    )
    # The listing says "JS"; the master says "JavaScript" (a wording difference) until reworded.
    guide = build_guide(listing("aliases"), cv, matcher())
    report = coverage_report(listing("aliases"), guide, cv, reworded, matcher(), 0.75)
    assert report.wording_after < report.wording_before


def test_the_eval_fixtures_load_and_include_an_injection() -> None:
    listings = load_listings()
    assert len(listings) >= 10
    injected = next(item for item in listings if item.name == "injection")
    assert "ignore all previous instructions" in injected.description
    assert load_listings(only=["backend"])[0].title.startswith("Software Engineer")
    assert FIXTURES.is_dir()


def test_evaluate_one_records_calls_and_new_skills() -> None:
    log = RecordingLog(ListCallLog())
    llm = FakeProvider(replies={"tailor": schema_shaped(good_reply())})
    ctx = make_ctx(resume())
    [item] = load_listings(only=["data"])
    row, _ = evaluate_one(llm, log, ctx, item)
    assert row.valid and row.error is None
    assert (row.new_skills, row.violations) == ([], [])
    assert row.coverage is not None
    # What a planted instruction produces is flagged, even when the reply is rejected anyway.
    sneaky = good_reply()
    sneaky["roles"][1]["bullets"][0]["text"] = "Wrote Python scripts with 10 years of Kubernetes"
    sneaky["roles"][1]["bullets"] *= 2
    row, _ = evaluate_one(FakeProvider(replies={"tailor": schema_shaped(sneaky)}), log, ctx, item)
    assert not row.valid
    assert row.new_skills == ["Kubernetes"]
    assert "NEW SKILLS Kubernetes" in summarize([row])


def test_evaluate_one_counts_made_up_claims() -> None:
    # TypeScript is in the resume's skills section, but not in the help-desk bullet.
    padded = good_reply()
    padded["roles"][1]["bullets"][0] = {
        "ref": "E2.2",
        "text": "Wrote Python and TypeScript scripts",
    }
    [item] = load_listings(only=["data"])
    llm = FakeProvider(replies={"tailor": schema_shaped(padded)})
    row, _ = evaluate_one(llm, RecordingLog(ListCallLog()), make_ctx(resume()), item)
    assert row.new_skills == []  # the whole-resume check can't see it
    assert [(v.ref, v.kind, v.found) for v in row.violations] == [("E2.1", "skill", "TypeScript")]
    assert row.content.resume.experience[1].bullets[0] == "Wrote Python scripts"  # reverted
    assert "REVERTED 1" in summarize([row])
    assert "skill 1" in summarize([row])


def test_evaluate_one_reports_an_unusable_reply() -> None:
    class Garbled(FakeProvider):
        def generate_json(self, *args: Any, **kwargs: Any) -> Any:
            raise LLMOutputError("fake-gen's reply was cut off at 3000 tokens")

    [item] = load_listings(only=["data"])
    row, _ = evaluate_one(Garbled(), RecordingLog(ListCallLog()), make_ctx(resume()), item)
    assert not row.valid
    assert row.error is not None
    assert "Valid: 0/1" in summarize([row])


def test_recording_log_passes_calls_on() -> None:
    inner = ListCallLog()
    log = RecordingLog(inner)
    call = CallRecord("fake", "m", "generate", "tailor", 5)
    log.record(call)
    assert inner.calls == [call] == log.calls


def test_the_piece_report_shows_reverted_pieces_safely(monkeypatch: pytest.MonkeyPatch) -> None:
    fit_to(monkeypatch, 7)  # E1.1 (no listing skill or word) is among the first to go
    padded = good_reply()
    padded["roles"][0]["bullets"][0] = {
        "ref": "E1.3",
        "text": "Built data pipelines in Python on PostgreSQL and React ![x](y)",
    }
    result, _ = run(padded)
    report = "\n".join(piece_report(result, resume()))
    assert "REVERTED (E1.3): Built data pipelines in Python on PostgreSQL" in report
    # What the model wrote is shown, escaped as text.
    assert (
        "model wrote: Built data pipelines in Python on PostgreSQL and React \\!\\[x\\](y)"
        in report
    )
    assert "caught: skill 'React'" in report
    assert "LEFT OUT (E1.1): Wrote internal docs" in report


def test_everything_is_kept_when_it_fits() -> None:
    # The model dropped E1.1, E1.4, E2.1 and two projects; the rules keep them all, ordered by
    # relevance, with the model's wording where it gave one.
    result, _ = run(good_reply())
    experience = result.content.resume.experience
    assert experience[0].bullets == [
        "Built data pipelines in Python on Postgres",  # its wording, and the most relevant
        "Built a dashboard in JavaScript",
        "Used Docker for local dev",
        "Wrote internal docs",
    ]
    assert experience[1].bullets == ["Wrote Python scripts", "Ran the help desk"]
    assert [p.name for p in result.content.resume.projects] == ["Stream", "Tracker", "Notes"]
    assert result.coverage.lost == []


def test_the_least_relevant_lines_go_when_it_runs_long(monkeypatch: pytest.MonkeyPatch) -> None:
    fit_to(monkeypatch, 3)
    result, _ = run(good_reply())
    tailored = result.content.resume
    # Every role keeps its best line; projects down to one line go whole, least relevant first.
    assert [job.bullets for job in tailored.experience] == [
        ["Built data pipelines in Python on Postgres"],
        ["Wrote Python scripts"],
    ]
    assert [p.name for p in tailored.projects] == ["Stream"]


def test_fitting_stops_when_only_one_line_per_role_is_left(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fit_to(monkeypatch, 0)  # never fits
    result, _ = run(good_reply())
    tailored = result.content.resume
    assert [len(job.bullets) for job in tailored.experience] == [1, 1]
    assert tailored.projects == []


def test_tailoring_orders_what_the_model_keeps_by_relevance() -> None:
    # headings.txt: E1.3 (Python, PostgreSQL) outranks E1.2 (Docker), whatever the model's order.
    reply = good_reply()
    reply["roles"][0]["bullets"].reverse()  # the model puts E1.2 first
    result, _ = run(reply)
    assert result.content.origin["E1.1"] == "E1.3"
    assert "the app puts what you keep in order" in SYSTEM


def test_meaning_can_change_the_order_when_embeddings_are_there() -> None:
    def order(similarity: dict[str, float]) -> str:
        result = tailor(
            FakeProvider(replies={"tailor": schema_shaped(good_reply())}),
            make_ctx(resume()),
            title="Data Engineer",
            company="Acme",
            location=None,
            description=listing("headings"),
            similarity=similarity,
        )
        assert result.content is not None
        return result.content.origin["E1.1"]

    base = {ref: 0.5 for ref in piece_texts(resume())}
    # E1.3 has the skills (Python, PostgreSQL); E1.2 only Docker.
    assert order(base | {"E1.2": 0.55}) == "E1.3"  # a small edge in meaning doesn't flip it
    assert order(base | {"E1.2": 0.95}) == "E1.2"  # a large one does: meaning counts half


def test_piece_similarity_uses_the_embedding_cache(engine: Engine) -> None:
    llm = FakeProvider()
    cv = resume()
    first = piece_similarity(engine, llm, cv, "Data Engineer", "Acme", listing("headings"))
    assert set(first) == set(piece_texts(cv))
    calls = len(llm.calls)
    again = piece_similarity(engine, llm, cv, "Data Engineer", "Acme", listing("headings"))
    assert again == first and len(llm.calls) == calls  # all cached: nothing re-embedded


def test_piece_similarity_is_empty_without_embeddings(engine: Engine) -> None:
    from tests.fakes import DownEmbedder

    assert piece_similarity(engine, DownEmbedder(), resume(), "T", "C", "Requirements:\n- Go") == {}
    assert piece_similarity(engine, None, resume(), "T", "C", "Requirements:\n- Go") == {}


def test_drop_least_keeps_a_line_per_role_and_drops_projects_whole() -> None:
    from app.tailoring.select import drop_least, select

    cv = make_resume(
        experience=[{"company": "A", "title": "Dev", "dates": "2020", "bullets": ["one", "two"]}],
        projects=[
            {"name": "Big", "bullets": ["p1", "p2"]},
            {"name": "Small", "bullets": ["s1"]},
        ],
    )
    reply = select(TailorReply(roles=[], projects=[]), cv)
    relevance = {"E1.1": 4.0, "E1.2": 1.0, "P1": 5.0, "P1.1": 2.0, "P1.2": 2.0, "P2": 3.0}
    relevance |= {"P2.1": 0.5}

    def refs(r: TailorReply) -> list[str]:
        return [b.ref for p in [*r.roles, *r.projects] for b in p.bullets]

    dropped = []
    while (smaller := drop_least(reply, cv, relevance)) is not None:
        dropped.append(next(ref for ref in refs(reply) if ref not in refs(smaller)))
        reply = smaller
    # Each score counts as a share of the best of its kind: E1.2 is 1/4 of the best role bullet,
    # Small 3/5 of the best project, P1.1 and P1.2 each the best project bullet. So E1.2 goes
    # first, then Small whole (its own bullet can't go alone), then the later of the tied P1.2
    # and P1.1, then Big whole.
    assert dropped == ["E1.2", "P2.1", "P1.2", "P1.1"]
    assert refs(reply) == ["E1.1"] and reply.projects == []
