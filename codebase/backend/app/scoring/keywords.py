"""Keyword coverage: how many of the listing's skills does your resume show? (spec FR-10, FR-11)"""

from dataclasses import dataclass

from app.resume.schema import MasterResume
from app.scoring.extract import ExtractedSkills
from app.scoring.skills import SkillMatcher


def resume_skills(resume: MasterResume, matcher: SkillMatcher) -> set[str]:
    """Every dictionary skill anywhere in the resume: the skills section, bullets, projects."""
    parts = [resume.summary or ""]
    for items in resume.skills.values():
        parts.extend(items)
    for job in resume.experience:
        parts.extend([job.title, *job.bullets])
    for project in resume.projects:
        parts.extend([project.name, *project.bullets])
    parts.extend(resume.certifications)
    return set(matcher.find("\n".join(parts)))


@dataclass
class Coverage:
    score: float | None  # 0-1; None when the listing names no known skills
    matched_required: list[str]
    missing_required: list[str]
    matched_nice: list[str]
    missing_nice: list[str]


def keyword_coverage(wanted: ExtractedSkills, have: set[str], required_share: float) -> Coverage:
    matched_required = [s for s in wanted.required if s in have]
    matched_nice = [s for s in wanted.nice if s in have]
    coverage = Coverage(
        score=None,
        matched_required=matched_required,
        missing_required=[s for s in wanted.required if s not in have],
        matched_nice=matched_nice,
        missing_nice=[s for s in wanted.nice if s not in have],
    )
    required = len(matched_required) / len(wanted.required) if wanted.required else None
    nice = len(matched_nice) / len(wanted.nice) if wanted.nice else None
    if required is not None and nice is not None:
        coverage.score = required_share * required + (1 - required_share) * nice
    else:
        coverage.score = required if required is not None else nice
    return coverage
