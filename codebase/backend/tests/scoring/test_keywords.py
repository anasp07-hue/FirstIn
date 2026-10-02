from app.scoring.extract import ExtractedSkills
from app.scoring.keywords import keyword_coverage, resume_skills
from tests.scoring.helpers import make_resume, matcher


def test_resume_skills_come_from_every_section() -> None:
    have = resume_skills(make_resume(), matcher())
    # Python/SQL/Docker/PostgreSQL/TypeScript from the skills list, AWS and Git from bullets.
    assert {"Python", "SQL", "Docker", "PostgreSQL", "TypeScript", "AWS", "Git"} <= have


def test_coverage_blends_required_and_nice() -> None:
    wanted = ExtractedSkills(required=["Python", "Go"], nice=["Docker", "Kafka"])
    cov = keyword_coverage(wanted, {"Python", "Docker"}, required_share=0.75)
    assert cov.score == 0.75 * 0.5 + 0.25 * 0.5
    assert cov.matched_required == ["Python"]
    assert cov.missing_required == ["Go"]  # a gap, listed, never suggested as an addition
    assert cov.missing_nice == ["Kafka"]


def test_only_required_skills_use_the_required_coverage_alone() -> None:
    cov = keyword_coverage(ExtractedSkills(["Python", "SQL"], []), {"Python"}, 0.75)
    assert cov.score == 0.5


def test_only_nice_skills_use_the_nice_coverage_alone() -> None:
    assert keyword_coverage(ExtractedSkills([], ["Docker"]), {"Docker"}, 0.75).score == 1.0


def test_no_skills_in_the_listing_means_no_score() -> None:
    assert keyword_coverage(ExtractedSkills([], []), {"Python"}, 0.75).score is None


def test_full_and_zero_coverage() -> None:
    wanted = ExtractedSkills(["Python"], ["Docker"])
    assert keyword_coverage(wanted, {"Python", "Docker"}, 0.75).score == 1.0
    assert keyword_coverage(wanted, set(), 0.75).score == 0.0
