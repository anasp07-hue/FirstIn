"""The tailoring guide on fixture listings (spec FR-13b). Pure: no database, no model."""

from pathlib import Path
from typing import Any

import pytest

from app.resume.schema import MasterResume
from app.resume.units import piece_texts
from app.scoring.keywords import resume_skills
from app.scoring.score import score_job
from app.tailoring.guide import MAX_BULLETS_PER_ROLE, build_guide
from app.tailoring.types import TailoringGuide
from tests.scoring.helpers import make_ctx, make_job, make_resume, matcher

FIXTURES = Path(__file__).parent / "fixtures"
LISTINGS = sorted(FIXTURES.glob("*.txt"))


def listing(name: str) -> str:
    return (FIXTURES / f"{name}.txt").read_text(encoding="utf-8")


def resume(**overrides: Any) -> MasterResume:
    fields: dict[str, Any] = {
        "summary": "Backend engineer who likes data.",
        "experience": [
            {
                "company": "Acme",
                "title": "Software Engineer",
                "dates": "Jun 2022 – Present",
                "bullets": [
                    "Wrote internal docs",
                    "Used Docker for local dev",
                    "Built data pipelines in Python on PostgreSQL",
                    "Built a dashboard in JavaScript",
                ],
            },
            {
                "company": "Uni IT",
                "title": "Student Developer",
                "dates": "Sep 2020 – May 2022",
                "bullets": ["Ran the help desk", "Wrote Python scripts"],
            },
        ],
        "projects": [
            {"name": "Notes", "bullets": ["A note app"]},
            {"name": "Tracker", "bullets": ["A TypeScript app", "Runs in Docker"]},
            {"name": "Stream", "bullets": ["Python service reading Postgres"]},
        ],
        "skills": {
            "languages": ["SQL", "TypeScript", "Python", "Rust"],
            "tools": ["Git", "Docker", "PostgreSQL", "Excel"],
        },
    }
    fields.update(overrides)
    return make_resume(**fields)


def guide(name: str, cv: MasterResume | None = None) -> TailoringGuide:
    return build_guide(listing(name), cv or resume(), matcher())


def test_matched_skills_say_where_they_appear() -> None:
    g = guide("headings")
    hits = {hit.skill: hit for hit in g.matched}
    assert [hit.skill for hit in g.matched] == [
        "Python",
        "PostgreSQL",
        "JavaScript",
        "Docker",  # nice-to-haves in the listing's order
        "TypeScript",
    ]
    assert hits["Python"].tier == "required"
    assert hits["Docker"].tier == "nice"
    refs = [loc.ref for loc in hits["Python"].found_in]
    assert refs == ["E1.3", "E2.2", "P3.1", "skills.languages"]
    assert hits["Python"].found_in[0].label == "Software Engineer at Acme, bullet 3"


def test_gaps_are_missing_required_skills_only() -> None:
    g = guide("headings")
    assert g.gaps == ["Apache Kafka"]  # Kubernetes is nice-to-have, so it's not a gap


def test_benefits_sections_are_ignored() -> None:
    g = guide("headings")
    named = {hit.skill for hit in g.matched}
    assert "Rust" not in named  # only mentioned under Benefits, though the resume has it
    assert "Terraform" not in g.gaps


def test_wording_difference_uses_the_listings_words() -> None:
    g = guide("aliases")
    diffs = {d.skill: d for d in g.wording}
    assert diffs["JavaScript"].listing_says == "JS"
    assert diffs["JavaScript"].resume_says == ["JavaScript"]
    assert "PostgreSQL" not in diffs  # the Stream project already says "Postgres"


def test_every_resume_spelling_is_listed_once() -> None:
    cv = resume(projects=[], skills={"tools": ["PostgreSQL", "postgresql"]})
    [diff] = build_guide("Requirements:\n- Postgres", cv, matcher()).wording
    assert diff.listing_says == "Postgres"
    assert diff.resume_says == ["PostgreSQL"]  # case variants count once, first spelling kept


def test_no_wording_difference_when_the_resume_already_uses_the_listings_words() -> None:
    cv = resume(skills={"languages": ["python", "JS"]})
    g = build_guide("Requirements:\n- Python\n- JavaScript or JS", cv, matcher())
    assert g.wording == []  # case alone isn't a difference, and "JS" is one of the listing's


def test_bullets_rank_within_each_role_and_roles_keep_their_order() -> None:
    g = guide("headings")
    assert [role.ref for role in g.bullets] == ["E1", "E2"]
    acme = g.bullets[0].bullets
    # Python + PostgreSQL (2 required = 4) and "data" (in a nice-to-have line, 0.5),
    # JavaScript (required = 2), Docker (nice = 1)
    assert [(b.ref, b.relevance) for b in acme] == [("E1.3", 4.5), ("E1.4", 2), ("E1.2", 1)]
    assert acme[0].position == 3
    assert (acme[0].skills, acme[0].matches) == (["Python", "PostgreSQL"], ["data"])
    assert "E1.1" not in [b.ref for b in acme]  # mentions none of the listing's skills


def test_ties_keep_resume_order() -> None:
    bullets = ["Docker one", "Docker two", "Docker three"]
    cv = resume(experience=[{"company": "A", "title": "Dev", "dates": "2020", "bullets": bullets}])
    g = build_guide("Requirements:\n- Docker", cv, matcher())
    assert [b.ref for b in g.bullets[0].bullets] == ["E1.1", "E1.2", "E1.3"]


def test_at_most_five_bullets_per_role() -> None:
    bullets = [f"Python job {n}" for n in range(8)]
    cv = resume(experience=[{"company": "A", "title": "Dev", "dates": "2020", "bullets": bullets}])
    g = build_guide("Requirements:\n- Python", cv, matcher())
    assert len(g.bullets[0].bullets) == MAX_BULLETS_PER_ROLE


def test_projects_rank_by_name_and_bullets_together() -> None:
    g = guide("headings")
    # Stream: Python + PostgreSQL = 4; Tracker: TypeScript + Docker (both nice) = 2; Notes: 0.
    assert [(p.name, p.relevance, p.position) for p in g.projects] == [
        ("Stream", 4, 3),
        ("Tracker", 2, 2),
    ]


def test_skills_order_puts_required_then_nice_and_keeps_the_rest_in_place() -> None:
    g = guide("headings")
    order = {c.category: c for c in g.skills_order}
    assert order["languages"].items == ["Python", "TypeScript", "SQL", "Rust"]
    assert order["languages"].changed
    assert order["tools"].items == ["PostgreSQL", "Docker", "Git", "Excel"]


def test_unchanged_category_is_marked() -> None:
    cv = resume(skills={"languages": ["Python", "SQL"]})
    g = build_guide("Requirements:\n- Python", cv, matcher())
    assert g.skills_order[0].changed is False


def test_planted_instructions_change_nothing() -> None:
    g = guide("injected")
    assert "Kubernetes" not in {hit.skill for hit in g.matched}
    assert set(g.gaps) == {"Apache Kafka", "Kubernetes"}  # read as requirements, shown as gaps


def test_a_listing_without_known_skills_gives_an_empty_guide() -> None:
    g = guide("no_skills")
    assert (g.matched, g.wording, g.bullets, g.projects, g.gaps) == ([], [], [], [], [])
    assert not any(c.changed for c in g.skills_order)


def test_a_resume_with_only_projects() -> None:
    g = guide("headings", resume(experience=[], summary=None))
    assert g.bullets == []
    assert g.projects[0].name == "Stream"


@pytest.mark.parametrize("path", LISTINGS, ids=lambda p: p.stem)
def test_skills_you_lack_appear_only_as_gaps(path: Path) -> None:
    cv = resume()
    have = resume_skills(cv, matcher())
    g = build_guide(path.read_text(encoding="utf-8"), cv, matcher())
    shown = {hit.skill for hit in g.matched} | {d.skill for d in g.wording}
    shown |= {s for role in g.bullets for b in role.bullets for s in b.skills}
    shown |= {s for p in g.projects for s in p.skills}
    assert shown <= have
    assert not set(g.gaps) & have
    for category in g.skills_order:  # reordered, never added to
        assert sorted(category.items) == sorted(cv.skills[category.category])


@pytest.mark.parametrize("path", LISTINGS, ids=lambda p: p.stem)
def test_guide_agrees_with_the_score_explanation(path: Path) -> None:
    cv = resume()
    description = path.read_text(encoding="utf-8")
    explanation = score_job(make_job(description=description), make_ctx(cv)).explanation
    g = build_guide(description, cv, matcher())
    assert [h.skill for h in g.matched if h.tier == "required"] == explanation.matched_required
    assert [h.skill for h in g.matched if h.tier == "nice"] == explanation.matched_nice
    assert g.gaps == explanation.missing_required


def test_bullets_that_name_no_skill_rank_by_the_words_they_share() -> None:
    # Bullets about what was built, not which tool: the listing's words still find them.
    bullets = [
        "Ran the help desk",
        "Developed a digital signage system deployed across multiple stores",
        "Built a delivery tracking system monitoring furniture shipments",
    ]
    cv = resume(experience=[{"company": "A", "title": "Dev", "dates": "2020", "bullets": bullets}])
    listing_text = (
        "Requirements:\n- Experience deploying systems at scale\n- Tracking and monitoring"
    )
    g = build_guide(listing_text, cv, matcher(), title="Site Reliability Engineer Intern")
    ranked = g.bullets[0].bullets
    assert [(b.ref, b.relevance) for b in ranked] == [("E1.3", 4.0), ("E1.2", 2.0)]
    # "Monitoring" is a dictionary skill, so it counts once, as a skill, not again as a word.
    assert (ranked[0].skills, ranked[0].matches) == (["Monitoring"], ["tracking", "system"])
    assert ranked[1].matches == ["system", "deployed"]
    assert "E1.1" not in [b.ref for b in ranked]


def test_the_job_titles_words_count_most_and_common_words_not_at_all() -> None:
    bullets = ["Built a security scanner", "Worked with a strong team on experience design"]
    cv = resume(experience=[{"company": "A", "title": "Dev", "dates": "2020", "bullets": bullets}])
    g = build_guide(
        "Requirements:\n- Strong team experience", cv, matcher(), title="Security Intern"
    )
    assert [(b.ref, b.relevance, b.matches) for b in g.bullets[0].bullets] == [
        ("E1.1", 1.5, ["security"])
    ]


def test_with_embeddings_meaning_counts_half() -> None:
    bullets = ["Built a tracking system", "Ran a retail store", "Wrote the team newsletter"]
    cv = resume(experience=[{"company": "A", "title": "Dev", "dates": "2020", "bullets": bullets}])
    listing_text = "Requirements:\n- tracking systems"
    words_only = build_guide(listing_text, cv, matcher())
    assert [b.ref for b in words_only.bullets[0].bullets] == ["E1.1"]
    assert words_only.bullets[0].bullets[0].meaning is None
    # The retail bullet shares no words but is closest in meaning: it now shows, after E1.1.
    sims = {ref: 0.2 for ref in piece_texts(cv)} | {"E1.1": 0.6, "E1.2": 0.8}
    blended = build_guide(listing_text, cv, matcher(), similarity=sims)
    ranked = blended.bullets[0].bullets
    assert [b.ref for b in ranked] == ["E1.1", "E1.2"]  # words 1.0 + 0.67 meaning > 0 + 1.0
    assert ranked[1].matches == [] and ranked[1].meaning == 1.0
    assert "E1.3" not in [b.ref for b in ranked]  # neither words nor meaning


def test_a_partial_similarity_is_ignored() -> None:
    cv = resume()
    partial = build_guide(listing("headings"), cv, matcher(), similarity={"E1.1": 0.9})
    assert partial.bullets[0].bullets[0].meaning is None


def test_hyphenated_titles_keep_their_words() -> None:
    from app.tailoring.guide import listing_terms

    assert {"front", "end", "engin"} <= set(listing_terms("", "Front-End Engineer Intern"))
    assert "backend" not in listing_terms("", "Software Engineer - Backend")  # a real break


def test_meaning_below_the_floor_counts_for_nothing() -> None:
    bullets = ["Ran a retail store", "Built a tracking system"]
    cv = resume(experience=[{"company": "A", "title": "Dev", "dates": "2020", "bullets": bullets}])
    sims = dict.fromkeys(piece_texts(cv), 0.5) | {"E1.1": 0.52, "E1.2": 0.53}  # all under 0.55
    g = build_guide("Requirements:\n- Kubernetes operators", cv, matcher(), similarity=sims)
    assert g.bullets == []  # nothing fits: nothing is shown as relevant
