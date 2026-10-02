from pathlib import Path

import pytest

from app.config import REPO_ROOT
from app.resume import (
    MasterResume,
    ResumeNotFoundError,
    ResumeParseError,
    ResumeValidationError,
    load_resume,
)

FIXTURES = Path(__file__).parent / "fixtures"
EXAMPLE = REPO_ROOT / "data" / "master_resume.example.yaml"


def errors_for(name: str) -> dict[str, str]:
    """Load an invalid fixture and return {location: full error text}."""
    with pytest.raises(ResumeValidationError) as caught:
        load_resume(FIXTURES / name)
    return {e.loc: str(e) for e in caught.value.errors}


def test_example_file_is_valid() -> None:
    resume = load_resume(EXAMPLE)
    assert resume.contact.name == "Jordan Example"
    first_job = resume.experience[0]
    assert first_job.dates.raw == "Jun 2022 – Present"
    assert first_job.dates.end is None
    assert resume.skills["languages"] == ["Python", "TypeScript", "SQL"]


def test_minimal_resume_needs_only_contact() -> None:
    resume = load_resume(FIXTURES / "valid_minimal.yaml")
    assert resume.experience == []
    assert resume.skills == {}


def test_missing_field_names_entry_and_field() -> None:
    errors = errors_for("missing_field.yaml")
    assert list(errors) == ["experience[1].dates"]
    assert "add a `dates:` line" in errors["experience[1].dates"]


def test_bad_date_names_field_and_shows_formats() -> None:
    errors = errors_for("bad_date.yaml")
    message = errors["experience[0].dates"]
    assert '"Jnu 2022 – Present"' in message
    assert "isn't a month name" in message
    assert "Jun 2022 – Present" in message  # the hint shows an accepted example


def test_end_before_start_is_rejected() -> None:
    errors = errors_for("end_before_start.yaml")
    assert "end date is before the start date" in errors["education[0].dates"]


def test_wrong_types_reports_every_problem() -> None:
    errors = errors_for("wrong_types.yaml")
    assert set(errors) == {"contact.phone", "experience[0].bullets", "skills"}
    assert "wrap the value in quotes" in errors["contact.phone"]
    assert "starting with `- `" in errors["experience[0].bullets"]
    assert "key: value" in errors["skills"]


def test_unknown_key_suggests_the_right_one() -> None:
    errors = errors_for("unknown_key.yaml")
    assert "did you mean `company`?" in errors["experience[0].compnay"]
    # The misspelled key also means `company` itself is missing.
    assert "experience[0].company" in errors


def test_yaml_syntax_error_gives_line_number() -> None:
    with pytest.raises(ResumeParseError, match=r"line 3, column \d+"):
        load_resume(FIXTURES / "syntax_error.yaml")


def test_empty_file() -> None:
    with pytest.raises(ResumeParseError, match="empty"):
        load_resume(FIXTURES / "empty.yaml")


def test_top_level_list_is_rejected(tmp_path: Path) -> None:
    path = tmp_path / "resume.yaml"
    path.write_text("- just\n- a list\n")
    with pytest.raises(ResumeParseError, match="top level"):
        load_resume(path)


def test_missing_file(tmp_path: Path) -> None:
    with pytest.raises(ResumeNotFoundError):
        load_resume(tmp_path / "nope.yaml")


def test_no_length_limits() -> None:
    """The master resume is a career inventory (FR-1): long lists are fine."""
    many = [f"Bullet {i}" for i in range(200)]
    resume = MasterResume.model_validate(
        {
            "contact": {"name": "A", "email": "a@example.com"},
            "experience": [
                {"company": f"Co {i}", "title": "Eng", "dates": "2020", "bullets": many}
                for i in range(30)
            ],
            "skills": {f"cat{i}": [f"skill{j}" for j in range(50)] for i in range(20)},
        }
    )
    assert len(resume.experience) == 30
    assert len(resume.experience[0].bullets) == 200


def test_tab_indent_explains_the_fix() -> None:
    with pytest.raises(ResumeParseError, match="line 3 is indented with a tab") as caught:
        load_resume(FIXTURES / "tab_indent.yaml")
    assert "replace the tab with spaces" in caught.value.reason


def test_blank_required_field_says_fill_it_in() -> None:
    errors = errors_for("blank_field.yaml")
    assert "is empty" in errors["contact.email"]
    assert "quotes" not in errors["contact.email"]


def test_example_application_info_is_read() -> None:
    info = load_resume(EXAMPLE).application_info
    assert info is not None
    assert info.authorized_countries == ["US"]
    assert info.needs_sponsorship is False
    assert info.answers["How did you hear about us?"] == "Company careers page"


def test_application_info_is_optional(tmp_path: Path) -> None:
    text = "\n".join(
        line for line in EXAMPLE.read_text().split("\napplication_info:")[0].splitlines()
    )
    path = tmp_path / "resume.yaml"
    path.write_text(text)
    assert load_resume(path).application_info is None


def test_application_info_rejects_unknown_keys_with_the_field_named(tmp_path: Path) -> None:
    base = EXAMPLE.read_text().split("\napplication_info:")[0]
    path = tmp_path / "resume.yaml"
    path.write_text(base + "\napplication_info:\n  needs_sponsership: true\n")
    with pytest.raises(ResumeValidationError) as caught:
        load_resume(path)
    assert "application_info.needs_sponsership" in {e.loc for e in caught.value.errors}
