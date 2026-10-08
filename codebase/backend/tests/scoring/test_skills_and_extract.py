import pytest

from app.config import ConfigError
from app.scoring.extract import extract_skills
from app.scoring.sections import split_tiers
from app.scoring.skills import build_matcher, load_matcher
from tests.scoring.helpers import matcher


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("We use Python and PostgreSQL.", {"Python", "PostgreSQL"}),
        ("JS, ES6 and TS experience", {"JavaScript", "TypeScript"}),
        ("C++ or C# required", {"C++", "C#"}),
        ("Experience with Node.js and Next.js", {"Node.js", "Next.js"}),
        ("Python-based tooling", {"Python"}),
        ("ASP.NET services", {".NET"}),
        ("Strong CI/CD and k8s skills", {"CI/CD", "Kubernetes"}),
    ],
)
def test_skills_are_found_through_aliases(text: str, expected: set[str]) -> None:
    assert expected <= set(matcher().find(text))


@pytest.mark.parametrize(
    "text",
    [
        "We go fast, so go ahead and apply.",  # "Go" only counts capitalised, never "go"
        "The javascript-free rust belt",  # lowercase rust is not Rust
        "Javascripting",  # whole words only
    ],
)
def test_ordinary_words_are_not_skills(text: str) -> None:
    found = set(matcher().find(text))
    assert "Rust" not in found
    assert "Java" not in found
    if text.startswith("We go fast"):
        assert "Go" not in found


def test_exact_case_skill_matches_the_capitalised_word() -> None:
    assert "Go" in matcher().find("Backend in Go and Python")
    assert "Go" in matcher().find("We write golang services")


def test_java_is_not_javascript() -> None:
    assert matcher().find("Java developer") == ["Java"]
    assert matcher().find("JavaScript developer") == ["JavaScript"]


def test_extra_skills_extend_the_dictionary(tmp_path) -> None:
    file = tmp_path / "skills.yaml"
    file.write_text("Python: [py3]\n")
    found = load_matcher(file, {"Snowflake": ["snowflake db"]})
    assert found.find("py3 and snowflake db") == ["Python", "Snowflake"]


def test_a_bad_dictionary_entry_names_the_skill() -> None:
    with pytest.raises(ConfigError, match="Python"):
        build_matcher({"Python": "py3"})


def test_missing_skills_file_says_how_to_fix(tmp_path) -> None:
    with pytest.raises(ConfigError, match="fix"):
        load_matcher(tmp_path / "nope.yaml", {})


DESCRIPTION = """About us
We are a Go shop with great benefits and Kubernetes perks.

Responsibilities:
- Build services with Docker.

Requirements:
- 3+ years of Python
- SQL and PostgreSQL
- Terraform is a plus

Nice to have:
- Kafka
- Python
"""


def test_sections_split_required_from_nice_to_have() -> None:
    skills = extract_skills(DESCRIPTION, matcher())
    assert skills.required == ["Python", "SQL", "PostgreSQL"]
    assert skills.nice == ["Docker", "Terraform", "Apache Kafka"]  # Python is required, not nice


def test_about_us_and_benefits_are_ignored() -> None:
    skills = extract_skills(DESCRIPTION, matcher())
    assert "Go" not in skills.required + skills.nice
    assert "Kubernetes" not in skills.required + skills.nice


def test_without_a_requirements_section_everything_is_required() -> None:
    skills = extract_skills("We need Python and Docker.\nGit is a plus.", matcher())
    assert skills.required == ["Python", "Docker"]
    assert skills.nice == ["Git"]


def test_responsibilities_only_count_as_required_when_nothing_else_is() -> None:
    only = extract_skills("Responsibilities:\n- Write Python", matcher())
    assert only.required == ["Python"]
    both = extract_skills("Responsibilities:\n- Write Python\nRequirements:\n- SQL", matcher())
    assert both.required == ["SQL"]
    assert both.nice == ["Python"]


def test_a_sentence_is_not_mistaken_for_a_heading() -> None:
    segments = split_tiers("You will need strong Python skills and care about quality.")
    assert [s.tier for s in segments] == ["required"]


def test_empty_description_has_no_skills() -> None:
    skills = extract_skills("", matcher())
    assert skills.required == [] and skills.nice == []


def test_one_letter_skills_do_not_match_ordinary_text() -> None:
    found = set(matcher().find("Go to market with C-level buyers, R&amp;D and a C grade."))
    assert not found & {"C", "R", "Go"}


def test_one_letter_skills_match_their_longer_aliases() -> None:
    assert "C" in matcher().find("Embedded C programming and C/C++")
    assert "R" in matcher().find("Analysis in R programming")


def test_bold_and_plain_headings_both_split_sections() -> None:
    text = (
        "**Requirements:**\n- Python\n**Nice to have**\n- Docker\n**Benefits**\n- Kubernetes perks"
    )
    skills = extract_skills(text, matcher())
    assert (skills.required, skills.nice) == (["Python"], ["Docker"])


def test_short_requirement_lines_are_not_swallowed_as_headings() -> None:
    skills = extract_skills("Requirements:\nPython experience\nSQL", matcher())
    assert skills.required == ["Python", "SQL"]
    skills = extract_skills(
        "Requirements:\nStrong Python skills\nExperience with Docker", matcher()
    )
    assert skills.required == ["Python", "Docker"]


def test_a_bare_heading_without_a_colon_still_works() -> None:
    skills = extract_skills("Requirements\nPython\nBenefits\nKubernetes perks", matcher())
    assert skills.required == ["Python"]


def test_about_you_is_a_requirements_section_not_company_blurb() -> None:
    from app.scoring.sections import split_tiers

    tiers = {s.text: s.tier for s in split_tiers("About You\n- Python\n- SQL")}
    assert tiers["- Python"] != "ignore"
    ignored = [s.tier for s in split_tiers("About Ramp\nWe build things")]
    assert "ignore" in ignored


def test_forms_in_returns_the_words_as_written() -> None:
    js = matcher().skill("JavaScript")
    assert js.forms_in("JS and javascript, not Node.js") == ["JS", "javascript"]
    go = matcher().skill("Go")
    assert go.forms_in("Go and golang; go ahead") == ["Go", "golang"]  # text order
    assert matcher().skill("C").forms_in("C-level, grade C, C programming") == ["C programming"]


def test_a_skill_followed_by_to_still_counts() -> None:
    found = set(matcher().find("Use Python to build services and Kafka to move data."))
    assert {"Python", "Apache Kafka"} <= found


@pytest.mark.parametrize(
    ("text", "skill"),
    [
        ("Ability to react to changing priorities", "React"),
        ("Add a node to the tree", "Node.js"),
        ("Express to the team what you need", "Express"),
        ("Excel to new heights", "Excel"),
    ],
)
def test_ambiguous_words_used_as_verbs_dont_count(text: str, skill: str) -> None:
    assert skill not in matcher().find(text)
    assert skill in matcher().find(text.replace(" to ", " and "))  # still a skill elsewhere


def test_ambiguous_must_be_true() -> None:
    m = build_matcher(
        {"Spark": {"aliases": ["spark"], "ambiguous": True}, "Flow": {"ambiguous": False}}
    )
    assert m.find("spark to life") == []
    assert m.find("flow to") == ["Flow"]
