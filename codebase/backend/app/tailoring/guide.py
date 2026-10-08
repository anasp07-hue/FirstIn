"""The tailoring guide: what to change in your resume for one listing (spec FR-13b).

Pure and rule-based: no database, no model. It reruns scoring's own skill extraction on the
listing and reads the resume piece by piece (app/resume/units.py), which also tells it *where*
each skill appears and *how* each side words it. That's more than the stored score explanation
keeps, and it always reflects the current resume, even before a rescore.

Everything it suggests moving or rewording is already in the resume. Skills the listing requires
and the resume doesn't show go in `gaps` and nowhere else.
"""

from collections import Counter

from app.resume.schema import MasterResume
from app.resume.units import ResumeUnit, resume_units
from app.scoring.extract import extract_skills
from app.scoring.sections import split_tiers
from app.scoring.skills import SkillMatcher
from app.tailoring.types import (
    KeywordHit,
    RankedBullet,
    RankedProject,
    ResumeLocation,
    RoleBullets,
    SkillCategoryOrder,
    TailoringGuide,
    WordingDifference,
)

MAX_BULLETS_PER_ROLE = 5
MAX_PROJECTS = 5
REQUIRED_WEIGHT = 2
NICE_WEIGHT = 1


def build_guide(description: str, resume: MasterResume, matcher: SkillMatcher) -> TailoringGuide:
    wanted = extract_skills(description, matcher)
    units = resume_units(resume)
    found = {unit.ref: matcher.find(unit.text) for unit in units}
    have = {skill for skills in found.values() for skill in skills}
    required = [s for s in wanted.required if s in have]
    nice = [s for s in wanted.nice if s in have]
    weights = {**dict.fromkeys(nice, NICE_WEIGHT), **dict.fromkeys(required, REQUIRED_WEIGHT)}

    listing_text = [s.text for s in split_tiers(description) if s.tier != "ignore"]
    listing_forms = {s: _forms(matcher, s, listing_text) for s in weights}
    resume_forms = {
        s: _forms(matcher, s, [u.text for u in units if s in found[u.ref]]) for s in weights
    }

    return TailoringGuide(
        matched=[
            KeywordHit(
                skill=skill,
                tier="required" if weights[skill] == REQUIRED_WEIGHT else "nice",
                listing_wording=_most_common(listing_forms[skill]),
                found_in=[_location(u) for u in units if skill in found[u.ref]],
            )
            for skill in [*required, *nice]
        ],
        wording=_wording(required + nice, listing_forms, resume_forms),
        bullets=_ranked_bullets(resume, units, found, weights),
        projects=_ranked_projects(resume, units, found, weights),
        skills_order=_skills_order(resume, matcher, weights),
        gaps=[s for s in wanted.required if s not in have],
    )


def _forms(matcher: SkillMatcher, skill: str, texts: list[str]) -> list[str]:
    return [form for text in texts for form in matcher.skill(skill).forms_in(text)]


def _most_common(forms: list[str]) -> str:
    return Counter(forms).most_common(1)[0][0]  # ties: the first one seen


def _location(unit: ResumeUnit) -> ResumeLocation:
    return ResumeLocation(ref=unit.ref, section=unit.section, label=unit.label)


def _wording(
    skills: list[str], listing: dict[str, list[str]], resume: dict[str, list[str]]
) -> list[WordingDifference]:
    """Skills where none of the listing's words for it appear in the resume (ignoring case)."""
    out = []
    for skill in skills:
        if {f.casefold() for f in listing[skill]} & {f.casefold() for f in resume[skill]}:
            continue
        out.append(
            WordingDifference(
                skill=skill,
                listing_says=_most_common(listing[skill]),
                resume_says=_distinct(resume[skill]),
            )
        )
    return out


def _distinct(forms: list[str]) -> list[str]:
    """Each form once, ignoring case, first spelling kept."""
    seen: dict[str, str] = {}
    for form in forms:
        seen.setdefault(form.casefold(), form)
    return list(seen.values())


def _skills_in(skills: list[str], weights: dict[str, int]) -> list[str]:
    """The listing's skills among `skills`, required first."""
    listed = [s for s in skills if s in weights]
    return sorted(listed, key=lambda s: -weights[s])


def _relevance(skills: list[str], weights: dict[str, int]) -> int:
    return sum(weights[s] for s in skills)


def _ranked_bullets(
    resume: MasterResume,
    units: list[ResumeUnit],
    found: dict[str, list[str]],
    weights: dict[str, int],
) -> list[RoleBullets]:
    """Within each role, its bullets by relevance. Roles stay in resume order (newest first)."""
    texts = {u.ref: u.text for u in units}
    roles = []
    for i, job in enumerate(resume.experience, 1):
        ranked = []
        for j in range(1, len(job.bullets) + 1):
            ref = f"E{i}.{j}"
            skills = _skills_in(found[ref], weights)
            if skills:
                ranked.append(
                    RankedBullet(
                        ref=ref,
                        text=texts[ref],
                        position=j,
                        skills=skills,
                        relevance=_relevance(skills, weights),
                    )
                )
        if ranked:
            ranked.sort(key=lambda b: -b.relevance)  # stable: ties keep resume order
            roles.append(
                RoleBullets(
                    ref=f"E{i}",
                    role=f"{job.title} at {job.company}",
                    bullets=ranked[:MAX_BULLETS_PER_ROLE],
                )
            )
    return roles


def _ranked_projects(
    resume: MasterResume,
    units: list[ResumeUnit],
    found: dict[str, list[str]],
    weights: dict[str, int],
) -> list[RankedProject]:
    """Projects by relevance, counting the name and every bullet."""
    ranked = []
    for i, project in enumerate(resume.projects, 1):
        refs = [f"P{i}", *(f"P{i}.{j}" for j in range(1, len(project.bullets) + 1))]
        seen = list(dict.fromkeys(s for ref in refs for s in found[ref]))
        skills = _skills_in(seen, weights)
        if skills:
            ranked.append(
                RankedProject(
                    ref=f"P{i}",
                    name=project.name,
                    position=i,
                    skills=skills,
                    relevance=_relevance(skills, weights),
                )
            )
    ranked.sort(key=lambda p: -p.relevance)
    return ranked[:MAX_PROJECTS]


def _skills_order(
    resume: MasterResume, matcher: SkillMatcher, weights: dict[str, int]
) -> list[SkillCategoryOrder]:
    """Within each category: required skills, then nice-to-have, then the rest as they were.

    Categories themselves keep their order; that's a matter of taste, not of the listing.
    """
    out = []
    for category, items in resume.skills.items():

        def rank(item: str) -> int:
            best = max((weights.get(s, 0) for s in matcher.find(item)), default=0)
            return -best

        ordered = sorted(items, key=rank)
        out.append(SkillCategoryOrder(category=category, items=ordered, changed=ordered != items))
    return out
