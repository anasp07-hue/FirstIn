"""Keyword coverage before and after tailoring (spec FR-18).

Both sides go through the same code scoring and the tailoring guide use, so "after" means what
the scorer and the guide would say about the tailored resume.
"""

from app.resume.schema import MasterResume
from app.scoring.extract import extract_skills
from app.scoring.keywords import keyword_coverage, resume_skills
from app.scoring.skills import SkillMatcher
from app.tailoring.guide import build_guide
from app.tailoring.types import CoverageReport, TailoringGuide


def coverage_report(
    description: str,
    guide_before: TailoringGuide,
    before: MasterResume,
    after: MasterResume,
    matcher: SkillMatcher,
    required_share: float,
) -> CoverageReport:
    wanted = extract_skills(description, matcher)
    have_before = resume_skills(before, matcher)
    have_after = resume_skills(after, matcher)
    listed = [*wanted.required, *wanted.nice]
    return CoverageReport(
        skills_before=keyword_coverage(wanted, have_before, required_share).score,
        skills_after=keyword_coverage(wanted, have_after, required_share).score,
        lost=[s for s in listed if s in have_before and s not in have_after],
        wording_before=len(guide_before.wording),  # the guide tailor() built for `before`
        wording_after=len(build_guide(description, after, matcher).wording),
    )
