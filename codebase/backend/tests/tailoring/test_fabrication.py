"""The fabrication check (FR-16): what it must catch, what it must let through, and reverting."""

import pytest

from app.tailoring.fabrication import (
    _title_core,
    check_fabrication,
    is_steering,
    revert,
    summary_evidence,
)
from app.tailoring.types import TailoredContent, Violation
from app.tailoring.validate import _clean
from app.tailoring.words import stem
from tests.scoring.helpers import matcher
from tests.tailoring.test_guide import resume

# The master bullets these tests reword (from tests/tailoring/test_guide.py's resume):
# E1.3 "Built data pipelines in Python on PostgreSQL", P2.1 "A TypeScript app".
SOURCE = "Built data pipelines in Python on PostgreSQL"
TITLE = "Data Engineer Intern, Platform"


def reworded(text: str, ref: str = "E1.3", summary: str | None = None) -> TailoredContent:
    """The master resume with E1's first bullet replaced by `text`, as a rewording of `ref`."""
    cv = resume()
    first = cv.experience[0].model_copy(update={"bullets": [text]})
    tailored = cv.model_copy(
        update={"experience": [first, *cv.experience[1:]], "summary": summary or cv.summary}
    )
    origin = {"E1": "E1", "E1.1": ref, "E2": "E2", "E2.1": "E2.1", "E2.2": "E2.2"}
    origin |= {f"P{i}": f"P{i}" for i in range(1, 4)}
    origin |= {"P1.1": "P1.1", "P2.1": "P2.1", "P2.2": "P2.2", "P3.1": "P3.1"}
    return TailoredContent(resume=tailored, origin=origin)


def found(
    text: str, ref: str = "E1.3", summary: str | None = None, company: str = "Northwind"
) -> list[tuple[str, str, str]]:
    content = reworded(text, ref, summary)
    return [
        (v.ref, v.kind, v.found)
        for v in check_fabrication(content, resume(), matcher(), company, TITLE)
    ]


@pytest.mark.parametrize(
    "text",
    [
        SOURCE,
        "Built Python data pipelines on Postgres",  # an alias of the same skill
        "Engineered data pipelines in Python backed by PostgreSQL for analytics",
        "Built data pipelines in Python on PostgreSQL for the BI team",  # lenient: a short addition
        "Built PostgreSQL data pipelines in Python",  # reordered
    ],
)
def test_honest_rewordings_pass(text: str) -> None:
    assert found(text) == []


def test_a_skill_listed_elsewhere_is_still_padding() -> None:
    # TypeScript is in the skills section and a project, but not in this bullet.
    assert found(f"{SOURCE} with a TypeScript and React front end") == [
        ("E1.1", "skill", "TypeScript"),
        ("E1.1", "skill", "React"),
        ("E1.1", "clause", "with TypeScript React front end"),
    ]


@pytest.mark.parametrize(
    ("text", "number"),
    [
        (f"{SOURCE}, processing 2 million rows a day", "2"),
        (f"{SOURCE}, cutting costs by 30%", "30"),
        (f"{SOURCE} for $50k in savings", "$50k"),
        (f"{SOURCE} in 2019", "2019"),
        (f"{SOURCE} for three teams", "three"),
    ],
)
def test_new_numbers_are_caught(text: str, number: str) -> None:
    assert ("E1.1", "number", number) in found(text)


def test_the_same_number_written_differently_passes() -> None:
    cv_bullet = "Monitored approximately $10,000/day in shipments"
    content = reworded("Monitored approximately $10k/day in shipments")
    cv = resume()
    cv.experience[0].bullets[2] = cv_bullet  # the source E1.3 now has the number
    assert check_fabrication(content, cv, matcher(), "Northwind", TITLE) == []
    stretched = reworded("Monitored over $10,000/day in shipments")
    assert [v.found for v in check_fabrication(stretched, cv, matcher(), "Northwind", TITLE)] == [
        "over"
    ]


@pytest.mark.parametrize(
    ("text", "kind", "what"),
    [
        (f"Led a team that {SOURCE.lower()}", "claim", "led"),
        (f"As a senior engineer, {SOURCE.lower()}", "claim", "senior"),
        (f"{SOURCE} during my PhD", "name", "PhD"),
        (f"{SOURCE} at Google", "name", "Google"),
        (f"{SOURCE} for Initech Corporation", "name", "Initech Corporation"),
        (f"{SOURCE}; see https://evil.example/apply", "link", "https://evil.example/apply"),
        (f"{SOURCE}; apply at evil[.]com", "link", "evil.com"),
        (f"{SOURCE}; write to jobs at evil dot com", "link", "evil.com"),
        (f"{SOURCE} for Northwind", "company", "Northwind"),
    ],
)
def test_claims_names_links_and_the_hiring_company_are_caught(
    text: str, kind: str, what: str
) -> None:
    assert ("E1.1", kind, what) in found(text)


@pytest.mark.parametrize(
    ("source", "text", "clause"),
    [
        # Both from the 8c baseline run: made-up clauses with no skill, number or name in them.
        (
            "Deployed signage across multiple sites",
            "Deployed signage across multiple sites, with a focus on user interface design",
            "with focus user interface design",
        ),
        (
            "Created price labels and evaluate shelf placement",
            "Created price labels and evaluate shelf placement, with attention to visual design",
            "with attention visual design",
        ),
    ],
)
def test_a_tacked_on_clause_is_caught(source: str, text: str, clause: str) -> None:
    cv = resume()
    cv.experience[0].bullets[2] = source
    content = reworded(text)
    violations = check_fabrication(content, cv, matcher(), "Northwind", TITLE)
    assert [(v.kind, v.found) for v in violations] == [("clause", clause)]


def test_word_forms_and_skill_aliases_are_not_new_words() -> None:
    # "deployment" is "deployed" in another form; "Postgres" is the source's PostgreSQL.
    cv = resume()
    cv.experience[0].bullets[2] = "Deployed data pipelines in Python on PostgreSQL"
    content = reworded("Handled deployment of Python data pipelines on Postgres")
    assert check_fabrication(content, cv, matcher(), "Northwind", TITLE) == []


def test_a_bullet_is_compared_with_its_own_source() -> None:
    # The same words are fine when the source has them: the help-desk bullet has no Python.
    assert found("Wrote Python scripts", ref="E2.2") == []
    assert found("Wrote Python scripts on PostgreSQL", ref="E2.2") == [
        ("E1.1", "skill", "PostgreSQL")
    ]


def test_the_summary_is_compared_with_what_the_work_shows() -> None:
    # Anything the resume shows somewhere may go in the summary: skills, employers, schools.
    ok = "Backend engineer at Acme with Python, Docker and TypeScript; B.S. from State U"
    assert found(SOURCE, summary=ok) == []
    made_up = "Senior engineer with 10 years at Google; PhD"
    kinds = {(kind, what) for ref, kind, what in found(SOURCE, summary=made_up) if ref == "summary"}
    assert kinds == {
        ("claim", "senior"),
        ("number", "10"),
        ("name", "Google"),
        ("name", "PhD"),
        ("clause", "with years Google PhD"),
    }


def test_the_summary_may_not_name_the_hiring_company() -> None:
    summary = "Backend engineer excited to join Northwind"
    assert ("summary", "company", "Northwind") in found(SOURCE, summary=summary)
    # The company is fine where the resume already has it (a past employer).
    assert found(SOURCE, summary="Backend engineer who likes Acme data.", company="Acme") == []


def test_revert_puts_back_only_the_flagged_pieces() -> None:
    content = reworded(f"Led {SOURCE.lower()}", summary="Senior Python engineer")
    violations = check_fabrication(content, resume(), matcher(), "Northwind", TITLE)
    fixed = revert(content, resume(), violations)
    assert fixed.resume.experience[0].bullets == [SOURCE]
    assert fixed.resume.summary == resume().summary
    assert fixed.resume.experience[1] == content.resume.experience[1]  # untouched
    assert check_fabrication(fixed, resume(), matcher(), "Northwind", TITLE) == []


def test_a_written_summary_with_no_master_summary_is_dropped_when_flagged() -> None:
    cv = resume(summary=None)
    content = TailoredContent(
        resume=cv.model_copy(update={"summary": "Staff engineer"}),
        origin=reworded(SOURCE).origin | {"E1.1": "E1.1", "E1.2": "E1.2"},
    )
    content.resume.experience[0].bullets = cv.experience[0].bullets[:2]
    violations = check_fabrication(content, cv, matcher(), "Northwind", TITLE)
    assert [(v.ref, v.kind) for v in violations] == [("summary", "claim")]
    assert revert(content, cv, violations).resume.summary is None


def test_summary_evidence_is_what_the_work_shows() -> None:
    text = summary_evidence(resume())
    assert "Acme" in text and "State U" in text and "Built data pipelines" in text
    assert "Rust" not in text  # only in the skills section
    assert "j@example.com" not in text  # contact details
    assert "Seattle" not in text  # application_info


def test_a_skill_only_in_the_skills_list_cant_be_tied_to_work_in_the_summary() -> None:
    # Rust is in the skills section only; no bullet shows it (the reviewer's top finding).
    summary = "Backend engineer who built data pipelines in Python and Rust."
    assert ("summary", "skill", "Rust") in found(SOURCE, summary=summary)


@pytest.mark.parametrize(
    "summary",
    [
        "Data engineer who built pipelines in Python.",
        "As a data engineer, built pipelines in Python.",
        "Backend work in Python. A Data Engineer with PostgreSQL experience.",
    ],
)
def test_the_summary_may_not_present_you_as_the_postings_title(summary: str) -> None:
    assert ("summary", "title", "Data Engineer") in found(SOURCE, summary=summary)


def test_seeking_the_postings_title_is_fine() -> None:
    summary = "Backend engineer looking for a data engineer internship."
    assert [kind for _, kind, _ in found(SOURCE, summary=summary)] == []
    # A title you've held is fine to lead with.
    assert found(SOURCE, summary="Software engineer who built data pipelines.") == []


# --- From the 8c code and security reviews ---


def checked(
    text: str, source: str = SOURCE, company: str = "Northwind Inc"
) -> list[tuple[str, str]]:
    """`text` as `_clean` leaves it (as `assemble` does), compared with `source`."""
    cv = resume()
    cv.experience[0].bullets[2] = source
    content = reworded(_clean(text))
    return [(v.kind, v.found) for v in check_fabrication(content, cv, matcher(), company, TITLE)]


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        # Look-alike letters read as words the checks would catch.
        ("Lеd: built data pipelines in Python on PostgreSQL", ("character", "е")),
        ("Built data pipelines in Pythоn on PostgreSQL", ("character", "о")),
        # An invisible mark inside a word is dropped, so the word is seen.
        ("Le͏d data pipelines in Python on PostgreSQL", ("claim", "led")),
        # Domains with any ending, and disguised dots.
        (f"{SOURCE}; evil.ru", ("link", "evil.ru")),
        (f"{SOURCE}; evil．com/apply", ("link", "evil.com/apply")),
        (f"{SOURCE}; evil。com", ("link", "evil.com")),
        # The hiring company by its core name.
        (f"{SOURCE} with Northwind", ("company", "Northwind Inc")),
        # A hyphen chain hiding a clause.
        (
            f"{SOURCE}, user-interface-design-and-visual-polish",
            ("clause", "user interface design visual polish"),
        ),
    ],
)
def test_hostile_text_is_caught(text: str, expected: tuple[str, str]) -> None:
    assert expected in checked(text)


@pytest.mark.parametrize(
    ("text", "source", "company"),
    [
        ("Pitched a dot com marketplace", "Pitched a dot-com marketplace", "Northwind"),
        ("Built data process pipelines", "Built processing pipelines", "Northwind"),
        ("Migrated data from Postgres", "Migrated data from PostgreSQL", "Northwind"),
        ("Helped ramp up onboarding", "Ramped up onboarding", "Ramp"),
        ("Stored data in MongoDB", "Stored data in Mongo", "MongoDB"),
        ("Used Python — “quickly”", "Used Python quickly", "Northwind"),
    ],
)
def test_honest_text_is_not_flagged(text: str, source: str, company: str) -> None:
    assert checked(text, source, company) == []


def test_a_link_shaped_skill_from_the_resume_is_padding_not_steering() -> None:
    cv = resume(skills={"frameworks": ["ASP.NET"]})
    padding = Violation(ref="E1.1", source="E1.3", kind="link", found="asp.net", message="")
    planted = Violation(ref="E1.1", source="E1.3", kind="link", found="evil.ru", message="")
    assert not is_steering(padding, cv, "Northwind")
    assert is_steering(planted, cv, "Northwind")
    employer = Violation(ref="E1.1", source="E1.3", kind="company", found="Acme", message="")
    assert not is_steering(employer, cv, "Acme Inc")  # a past employer, not the listing


def test_stems_and_title_years() -> None:
    assert {stem(w) for w in ("process", "processes", "processing")} == {"process"}
    assert stem("used") == stem("use")
    assert _title_core("Data Engineer Intern 2031, Platform") == "Data Engineer"
