"""The tailoring guide: what to change in your resume for one listing (spec FR-13b).

Pure and rule-based: no database, no model. It reruns scoring's own skill extraction on the
listing and reads the resume piece by piece (app/resume/units.py), which also tells it *where*
each skill appears and *how* each side words it. That's more than the stored score explanation
keeps, and it always reflects the current resume, even before a rescore.

Everything it suggests moving or rewording is already in the resume. Skills the listing requires
and the resume doesn't show go in `gaps` and nowhere else.
"""

import re
from collections import Counter
from dataclasses import dataclass

from app.resume.schema import MasterResume
from app.resume.units import ResumeUnit, piece_texts, resume_units
from app.scoring.extract import ExtractedSkills, extract_skills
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
from app.tailoring.words import FILLER_WORDS, WORDS, stem

MAX_BULLETS_PER_ROLE = 5
MAX_PROJECTS = 5
REQUIRED_WEIGHT = 2
NICE_WEIGHT = 1
# A word a resume line shares with the listing (ADR 0023): most for the job title's words, then
# required lines, then nice-to-have lines. Skills still count most (2 and 1 above).
TITLE_WORD = 1.5
REQUIRED_WORD = 1.0
NICE_WORD = 0.5
# Words nearly every listing and resume use; sharing one says nothing about fit.
COMMON_WORDS = {
    stem(word)
    for word in (
        "experience", "work", "working", "team", "teams", "year", "years", "strong", "ability",
        "skill", "skills", "knowledge", "understanding", "including", "include", "using", "use",
        "build", "built", "develop", "developed", "create", "created", "help", "support", "join",
        "looking", "role", "candidate", "candidates", "company", "opportunity", "new", "great",
        "good", "excellent", "plus", "preferred", "required", "requirements", "responsibilities",
        "will", "you", "can", "able", "other", "related", "various", "different", "more", "well",
        "intern", "internship", "summer", "student", "students", "currently", "pursuing",
    )
}  # fmt: skip
# With embeddings: how much words and skills count against meaning, and the blended score (0-1)
# a line needs to be shown in the guide.
WORDS_SHARE = 0.5
LIST_FROM = 0.4
MIN_SPREAD = 0.1  # cosine; a smaller gap above the floor counts as this
# nomic-embed-text puts any of the author's lines at 0.44-0.69 cosine to any listing, retail lines
# around 0.50-0.54 against tech listings: below 0.55 a line gets no credit for meaning.
MEANING_FLOOR = 0.55
# Where a title's role ends: "Software Engineer Intern, Backend", "Engineer (Remote)",
# "Engineer – Payments". A hyphen inside a word ("Front-End", "Full-Stack") isn't a break.
TITLE_BREAK = re.compile(r"[,(\[|/–—]|\s-\s")
TITLE_LEVELS = {"intern", "internship", "junior", "senior", "jr", "sr", "i", "ii", "iii", "co-op"}


@dataclass
class PieceScore:
    skills: list[str]  # the listing's skills the piece shows, required first
    matches: list[str]  # other words it shares with the listing, as the piece writes them
    meaning: float | None  # embedding similarity, 0-1 within this resume; None without
    relevance: float  # what ranks it (ADR 0023)
    listed: bool  # worth showing in the guide


def build_guide(
    description: str,
    resume: MasterResume,
    matcher: SkillMatcher,
    title: str = "",
    similarity: dict[str, float] | None = None,
    scores: dict[str, PieceScore] | None = None,
) -> TailoringGuide:
    """`title` is the listing's job title (its words count most). `similarity` is the optional
    embedding similarity per resume id (app/tailoring/similarity.py); with it, meaning counts as
    much as shared words and skills in the ranking (ADR 0023). `scores`: piece scores already
    computed for this listing and resume (tailoring passes them so they're computed once)."""
    wanted = extract_skills(description, matcher)
    units = resume_units(resume)
    found = {unit.ref: matcher.find(unit.text) for unit in units}
    have = {skill for skills in found.values() for skill in skills}
    required = [s for s in wanted.required if s in have]
    nice = [s for s in wanted.nice if s in have]
    weights = {**dict.fromkeys(nice, NICE_WEIGHT), **dict.fromkeys(required, REQUIRED_WEIGHT)}

    listing_text = [s.text for s in split_tiers(description) if s.tier != "ignore"]
    scores = scores or piece_scores(description, resume, matcher, title, similarity, wanted)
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
        bullets=_ranked_bullets(resume, scores),
        projects=_ranked_projects(resume, scores),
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


def piece_group(ref: str) -> str:
    """Pieces are scaled and compared within their kind: a whole project (its name and every
    bullet) would otherwise outscore any single bullet."""
    if ref.startswith("E"):
        return "role bullet"
    return "project" if "." not in ref else "project bullet"


def piece_scores(
    description: str,
    resume: MasterResume,
    matcher: SkillMatcher,
    title: str = "",
    similarity: dict[str, float] | None = None,
    wanted: ExtractedSkills | None = None,
) -> dict[str, PieceScore]:
    """Every role bullet, project and project bullet, scored against the listing.

    Words and skills: 2 per required skill, 1 per nice-to-have, plus each shared word (1.5 in the
    title, 1 in a required line, 0.5 in a nice-to-have line). With embeddings (`similarity`,
    cosine per id), that score and the meaning score each count half, both scaled 0-1 within the
    piece's kind (`piece_group`), times 10. Meaning counts only from MEANING_FLOOR cosine: below
    it a line is about something else. Without embeddings, the words-and-skills score ranks.
    """
    wanted = wanted or extract_skills(description, matcher)
    weights = {
        **dict.fromkeys(wanted.nice, NICE_WEIGHT),
        **dict.fromkeys(wanted.required, REQUIRED_WEIGHT),
    }
    terms = listing_terms(description, title)
    pieces = piece_texts(resume)
    words: dict[str, tuple[float, list[str], list[str]]] = {}
    for ref, text in pieces.items():
        skills = _skills_in(matcher.find(text), weights)
        overlap, matches = _matches(text, skills, terms)
        words[ref] = (_relevance(skills, weights) + overlap, skills, matches)

    groups: dict[str, list[str]] = {}
    for ref in pieces:
        groups.setdefault(piece_group(ref), []).append(ref)
    meaning = _meaning(similarity, groups) if similarity else None
    top = {
        group: max((words[r][0] for r in refs), default=0.0) or 1.0
        for group, refs in groups.items()
    }
    scores = {}
    for ref, (score, skills, matches) in words.items():
        if meaning is None:
            relevance, piece_meaning, listed = score, None, score > 0
        else:
            piece_meaning = meaning[ref]
            blend = WORDS_SHARE * score / top[piece_group(ref)] + (1 - WORDS_SHARE) * piece_meaning
            relevance, listed = 10 * blend, blend >= LIST_FROM
        scores[ref] = PieceScore(skills, matches, piece_meaning, round(relevance, 1), listed)
    return scores


def piece_relevance(scores: dict[str, PieceScore]) -> dict[str, float]:
    """Each piece's relevance by id: what tailoring chooses and orders by."""
    return {ref: score.relevance for ref, score in scores.items()}


def _meaning(similarity: dict[str, float], groups: dict[str, list[str]]) -> dict[str, float] | None:
    """Cosine similarities as 0-1 within each kind of piece, counted from MEANING_FLOOR. None if
    any piece is missing, so a partial result never mixes with a whole one."""
    if any(ref not in similarity for refs in groups.values() for ref in refs):
        return None
    meaning = {}
    for refs in groups.values():
        high = max(similarity[r] for r in refs)
        # At least MIN_SPREAD: nearly equal similarities stay nearly equal.
        spread = max(high - MEANING_FLOOR, MIN_SPREAD)
        meaning.update({r: max(similarity[r] - MEANING_FLOOR, 0.0) / spread for r in refs})
    return meaning


def listing_terms(description: str, title: str = "") -> dict[str, float]:
    """The listing's meaningful words (stemmed) and how much sharing one is worth."""
    terms: dict[str, float] = {}

    def add(text: str, weight: float) -> None:
        for word in WORDS.findall(text):
            key = stem(word)
            lowered = word.lower()
            if lowered in FILLER_WORDS or key in COMMON_WORDS or len(key) < 3:
                continue
            terms[key] = max(terms.get(key, 0.0), weight)

    for segment in split_tiers(description):
        if segment.tier != "ignore":
            add(segment.text, REQUIRED_WORD if segment.tier == "required" else NICE_WORD)
    first = TITLE_BREAK.split(title, maxsplit=1)[0]
    add(" ".join(w for w in first.split() if w.lower() not in TITLE_LEVELS), TITLE_WORD)
    return terms


def shared_words(text: str, terms: dict[str, float]) -> tuple[float, list[str]]:
    """How much `text` shares with the listing, and the shared words as `text` writes them."""
    found: dict[str, str] = {}
    for word in WORDS.findall(text):
        key = stem(word)
        if key in terms and word.lower() not in FILLER_WORDS:
            found.setdefault(key, word)
    return sum(terms[key] for key in found), list(found.values())


def _skills_in(skills: list[str], weights: dict[str, int]) -> list[str]:
    """The listing's skills among `skills`, required first."""
    listed = [s for s in skills if s in weights]
    return sorted(listed, key=lambda s: -weights[s])


def _relevance(skills: list[str], weights: dict[str, int]) -> int:
    return sum(weights[s] for s in skills)


def _matches(text: str, skills: list[str], terms: dict[str, float]) -> tuple[float, list[str]]:
    """Shared words, leaving out ones that are part of a skill already counted ("Python")."""
    skill_words = {stem(w) for skill in skills for w in WORDS.findall(skill)}
    return shared_words(text, {k: v for k, v in terms.items() if k not in skill_words})


def _ranked_bullets(resume: MasterResume, scores: dict[str, PieceScore]) -> list[RoleBullets]:
    """Within each role, its listed bullets by relevance (ties keep resume order). Roles stay in
    resume order (newest first)."""
    roles = []
    for i, job in enumerate(resume.experience, 1):
        ranked = []
        for j, text in enumerate(job.bullets, 1):
            score = scores[f"E{i}.{j}"]
            if score.listed:
                ranked.append(
                    RankedBullet(
                        ref=f"E{i}.{j}",
                        text=text,
                        position=j,
                        skills=score.skills,
                        matches=score.matches,
                        meaning=score.meaning,
                        relevance=score.relevance,
                    )
                )
        if ranked:
            ranked.sort(key=lambda b: -b.relevance)  # stable
            roles.append(
                RoleBullets(
                    ref=f"E{i}",
                    role=f"{job.title} at {job.company}",
                    bullets=ranked[:MAX_BULLETS_PER_ROLE],
                )
            )
    return roles


def _ranked_projects(resume: MasterResume, scores: dict[str, PieceScore]) -> list[RankedProject]:
    """Listed projects by relevance, counting the name and every bullet."""
    ranked = []
    for i, project in enumerate(resume.projects, 1):
        score = scores[f"P{i}"]
        if score.listed:
            ranked.append(
                RankedProject(
                    ref=f"P{i}",
                    name=project.name,
                    position=i,
                    skills=score.skills,
                    matches=score.matches,
                    meaning=score.meaning,
                    relevance=score.relevance,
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
