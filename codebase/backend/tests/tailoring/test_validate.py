"""Auto-tailor's structural check and assembly (FR-15). Pure: no database, no model."""

from typing import Any

import pytest

from app.resume.schema import MasterResume
from app.resume.units import resume_units
from app.tailoring.guide import build_guide
from app.tailoring.types import TailoredContent, TailorReply
from app.tailoring.validate import assemble, check_reply
from tests.scoring.helpers import matcher
from tests.tailoring.test_guide import listing, resume

ALL = {u.ref for u in resume_units(resume())}


def good_reply(**overrides: Any) -> dict[str, Any]:
    reply: dict[str, Any] = {
        "summary": "Backend engineer who builds data pipelines in Python.",
        "roles": [
            {
                "ref": "E1",
                "bullets": [
                    {"ref": "E1.3", "text": "Built data pipelines in Python on Postgres"},
                    {"ref": "E1.2", "text": "Used Docker for local dev"},
                ],
            },
            {"ref": "E2", "bullets": [{"ref": "E2.2", "text": "Wrote Python scripts"}]},
        ],
        "projects": [
            {"ref": "P3", "bullets": [{"ref": "P3.1", "text": "Python service reading Postgres"}]}
        ],
    }
    reply.update(overrides)
    return reply


def kinds(
    reply: dict[str, Any], shown: set[str] = ALL, cv: MasterResume | None = None
) -> list[str]:
    problems = check_reply(TailorReply.model_validate(reply), cv or resume(), shown)
    return [p.kind for p in problems]


def build(
    reply: dict[str, Any], shown: set[str] = ALL, cv: MasterResume | None = None
) -> TailoredContent:
    cv = cv or resume()
    parsed = TailorReply.model_validate(reply)
    assert check_reply(parsed, cv, shown) == []
    order = build_guide(listing("headings"), cv, matcher()).skills_order
    return assemble(parsed, cv, shown, order)


def test_a_good_reply_has_no_problems() -> None:
    assert kinds(good_reply()) == []


@pytest.mark.parametrize(
    ("roles", "expected"),
    [
        # a bullet that doesn't exist, and one that isn't a bullet at all
        ([{"ref": "E1", "bullets": [{"ref": "E1.9", "text": "x"}]}], "unknown_ref"),
        ([{"ref": "E1", "bullets": [{"ref": "E1", "text": "x"}]}], "wrong_parent"),
        # a bullet moved to another role
        (
            [{"ref": "E1", "bullets": [{"ref": "E2.1", "text": "Ran the help desk"}]}],
            "wrong_parent",
        ),
        # the same bullet twice
        (
            [
                {
                    "ref": "E1",
                    "bullets": [{"ref": "E1.1", "text": "a"}, {"ref": "E1.1", "text": "b"}],
                }
            ],
            "duplicate",
        ),
        ([{"ref": "E1", "bullets": [{"ref": "E1.1", "text": "   "}]}], "empty"),
        ([{"ref": "E1", "bullets": []}], "empty"),  # every bullet of a role dropped
        ([{"ref": "E1", "bullets": [{"ref": "E1.1", "text": "word " * 100}]}], "too_long"),
        ([{"ref": "Acme", "bullets": []}], "unknown_ref"),
        ([{"ref": "P1", "bullets": []}], "unknown_ref"),  # a project isn't a role
    ],
)
def test_impossible_choices_are_problems(roles: list[dict[str, Any]], expected: str) -> None:
    reply = good_reply(roles=[*roles, *good_reply()["roles"][1:]])
    assert expected in kinds(reply)


def test_every_role_must_stay() -> None:
    reply = good_reply(roles=good_reply()["roles"][:1])
    assert kinds(reply) == ["missing_role"]


def test_a_role_listed_twice_is_a_problem() -> None:
    role = good_reply()["roles"][1]
    assert "duplicate" in kinds(good_reply(roles=[*good_reply()["roles"], role]))


def test_only_pieces_the_model_was_shown_can_be_chosen() -> None:
    assert kinds(good_reply(), ALL - {"P3", "P3.1"}) == ["not_shown"]


def test_projects_can_be_dropped_but_not_invented() -> None:
    assert kinds(good_reply(projects=[])) == []
    assert kinds(good_reply(projects=[{"ref": "P9", "bullets": []}])) == ["unknown_ref"]


def test_summary_limits() -> None:
    assert kinds(good_reply(summary=None)) == []
    assert kinds(good_reply(summary="  ")) == []  # blank: the master's summary stays
    assert kinds(good_reply(summary="word " * 200)) == ["too_long"]


def test_a_long_bullet_may_grow_a_little() -> None:
    long = "Built a thing " * 30  # 420 characters
    cv = resume(
        experience=[{"company": "Acme", "title": "Dev", "dates": "2020", "bullets": [long]}]
    )
    shown = {u.ref for u in resume_units(cv)}
    role = {"ref": "E1", "bullets": [{"ref": "E1.1", "text": long + "for the team"}]}
    assert kinds(good_reply(roles=[role]), shown, cv) == []


def test_assembly_takes_every_fact_from_the_master() -> None:
    content = build(good_reply())
    cv, tailored = resume(), content.resume
    assert tailored.contact == cv.contact
    assert tailored.education == cv.education
    assert tailored.certifications == cv.certifications
    assert tailored.application_info is None
    for before, after in zip(cv.experience, tailored.experience, strict=True):
        assert (after.company, after.title, after.dates, after.location) == (
            before.company,
            before.title,
            before.dates,
            before.location,
        )
    assert tailored.experience[0].bullets == [
        "Built data pipelines in Python on Postgres",
        "Used Docker for local dev",
    ]
    assert tailored.summary == "Backend engineer who builds data pipelines in Python."


def test_origin_maps_each_tailored_piece_to_its_source() -> None:
    content = build(good_reply())
    assert content.origin == {
        "E1": "E1",
        "E1.1": "E1.3",
        "E1.2": "E1.2",
        "E2": "E2",
        "E2.1": "E2.2",
        "P1": "P3",
        "P1.1": "P3.1",
    }
    assert [p.name for p in content.resume.projects] == ["Stream"]


def test_the_skills_section_follows_the_rules_not_the_model() -> None:
    content = build(good_reply())
    # headings.txt requires Python and PostgreSQL and would like TypeScript and Docker: each
    # category puts required skills first, then nice-to-have, then the rest as they were.
    assert content.resume.skills == {
        "languages": ["Python", "TypeScript", "SQL", "Rust"],
        "tools": ["PostgreSQL", "Docker", "Git", "Excel"],
    }


def test_pieces_cut_for_length_are_kept_as_written() -> None:
    shown = ALL - {"E2", "E2.1", "E2.2", "P2", "P2.1", "P2.2"}
    reply = good_reply(roles=good_reply()["roles"][:1])
    content = build(reply, shown)
    assert content.resume.experience[1].bullets == ["Ran the help desk", "Wrote Python scripts"]
    assert content.origin["E2.1"] == "E2.1"
    # the chosen project first, then the one the model never saw
    assert [p.name for p in content.resume.projects] == ["Stream", "Tracker"]
    assert content.origin["P2"] == "P2"


def test_a_blank_summary_keeps_the_master_one_and_none_can_be_written() -> None:
    assert build(good_reply(summary=None)).resume.summary == resume().summary
    no_summary = resume(summary=None)
    shown = {u.ref for u in resume_units(no_summary)}
    written = build(good_reply(summary="Python developer."), shown, no_summary)
    assert written.resume.summary == "Python developer."


def test_the_tailored_resume_is_a_valid_master_resume() -> None:
    content = build(good_reply())
    again = MasterResume.model_validate(content.resume.model_dump(mode="json"))
    assert again == content.resume


def test_rank_puts_kept_pieces_in_order_of_relevance() -> None:
    # The model kept E1.3 then E1.2; the ranking says E1.2 matters more, so it goes first.
    rank = {"E1.2": 5.0, "E1.3": 2.0, "P1": 1.0, "P3": 0.0}
    reply = good_reply(
        projects=[
            {"ref": "P3", "bullets": [{"ref": "P3.1", "text": "Python service reading Postgres"}]},
            {"ref": "P1", "bullets": [{"ref": "P1.1", "text": "A note app"}]},
        ]
    )
    parsed = TailorReply.model_validate(reply)
    order = build_guide(listing("headings"), resume(), matcher()).skills_order
    content = assemble(parsed, resume(), ALL, order, rank)
    assert content.resume.experience[0].bullets[0] == "Used Docker for local dev"
    assert [p.name for p in content.resume.projects] == ["Notes", "Stream"]
    assert content.origin["E1.1"] == "E1.2" and content.origin["P1"] == "P1"


def test_ties_keep_the_replys_order() -> None:
    parsed = TailorReply.model_validate(good_reply())
    order = build_guide(listing("headings"), resume(), matcher()).skills_order
    assert assemble(parsed, resume(), ALL, order, {}).origin["E1.1"] == "E1.3"
