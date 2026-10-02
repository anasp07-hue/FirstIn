"""Pull required and nice-to-have skills out of a job description (spec 4.3, FR-10)."""

from dataclasses import dataclass

from app.scoring.sections import split_tiers
from app.scoring.skills import SkillMatcher


@dataclass
class ExtractedSkills:
    required: list[str]
    nice: list[str]  # never repeats a required skill


def extract_skills(description: str, matcher: SkillMatcher) -> ExtractedSkills:
    required: dict[str, None] = {}  # dicts keep first-seen order
    nice: dict[str, None] = {}
    for segment in split_tiers(description):
        if segment.tier == "ignore":
            continue
        target = required if segment.tier == "required" else nice
        for skill in matcher.find(segment.text):
            target.setdefault(skill)
    return ExtractedSkills(list(required), [skill for skill in nice if skill not in required])
