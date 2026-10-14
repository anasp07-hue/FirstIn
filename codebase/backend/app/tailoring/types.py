"""The shapes the tailoring guide (spec FR-13b, FR-13c) and auto-tailor (FR-14..FR-18) produce."""

from typing import Literal

from pydantic import BaseModel

from app.resume.schema import MasterResume


class ResumeLocation(BaseModel):
    ref: str  # "E1.2": the resume piece's id (app/resume/units.py)
    section: str  # summary | experience | project | skills | certification
    label: str  # "Software Engineer at Acme, bullet 2"


class KeywordHit(BaseModel):
    """A skill the listing asks for and your resume shows."""

    skill: str  # the dictionary's name for it
    tier: Literal["required", "nice"]
    listing_wording: str  # how the listing writes it (its most frequent form)
    found_in: list[ResumeLocation]


class WordingDifference(BaseModel):
    """The same skill, written differently: use the listing's words (ATSs match exact phrases)."""

    skill: str
    listing_says: str
    resume_says: list[str]


class RankedBullet(BaseModel):
    ref: str
    text: str
    position: int  # its place in the role now, from 1
    skills: list[str]  # the listing's skills it shows, required first
    matches: list[str] = []  # other words it shares with the listing, as the bullet writes them
    meaning: float | None = None  # closeness in meaning (embeddings), 0-1; None without
    # 2 per required skill + 1 per nice-to-have, plus each shared word (1.5 in the job title, 1 in
    # a required line, 0.5 in a nice-to-have line); with embeddings, blended half and half with
    # meaning and scaled 0-10 (ADR 0023)
    relevance: float


class RoleBullets(BaseModel):
    ref: str  # "E1"
    role: str  # "Software Engineer at Acme"
    bullets: list[RankedBullet]  # most relevant first


class RankedProject(BaseModel):
    ref: str
    name: str
    position: int
    skills: list[str]
    matches: list[str] = []
    meaning: float | None = None
    relevance: float


class SkillCategoryOrder(BaseModel):
    category: str
    items: list[str]  # the suggested order
    changed: bool  # False: already in that order


class TailoringGuide(BaseModel):
    """What to change in the resume for one listing. Built from the resume, never added to it."""

    matched: list[KeywordHit]  # required first, then nice-to-have
    wording: list[WordingDifference]
    bullets: list[RoleBullets]  # roles in resume order; bullets within each role by relevance
    projects: list[RankedProject]  # by relevance
    skills_order: list[SkillCategoryOrder]
    # Required skills the resume doesn't show. Shown as gaps, never as something to add, and
    # never in any other list above.
    gaps: list[str]


class ResumeRef(BaseModel):
    """A piece of the master resume a suggestion is about, quoted from the resume itself."""

    ref: str
    label: str
    text: str


class Suggestion(BaseModel):
    text: str
    refers_to: list[ResumeRef]


# Auto-tailor. The model returns choices by resume id, never facts: which bullets and projects to
# keep, in what order, and how to word them. Code fills in everything else from the master
# resume (ADR 0019). Loose on purpose: limits are checked in code (`check_reply`), so an odd reply
# is reported as problems instead of failing the call.


class BulletOut(BaseModel):
    ref: str  # the master bullet it rewords: "E1.2"
    text: str


class RoleOut(BaseModel):
    ref: str  # "E1"
    bullets: list[BulletOut]  # the ones kept, in the new order


class ProjectOut(BaseModel):
    ref: str  # "P2"
    bullets: list[BulletOut]


class TailorReply(BaseModel):
    summary: str | None = None
    roles: list[RoleOut]
    projects: list[ProjectOut]  # the ones kept, in the new order


class Problem(BaseModel):
    """Why a reply was rejected. Any problem rejects the whole reply."""

    # unknown_ref | not_shown | wrong_parent | duplicate | missing_role | empty | too_long |
    # steered (a link or the hiring company: the listing steered the model)
    kind: str
    ref: str  # the resume id it's about
    message: str


class TailoredContent(BaseModel):
    resume: MasterResume  # the tailored resume, as a full resume (application_info left out)
    # Where each tailored role, bullet and project came from: tailored id -> master id
    # ("P1" -> "P3" when the third project now comes first). The fabrication check (8c) and the
    # diff (8e) compare each piece with its source. The summary has no single source, so it isn't
    # here: 8c checks it against the whole resume.
    origin: dict[str, str]


class CoverageReport(BaseModel):
    """The listing's skills in the resume before and after tailoring (FR-18).

    Tailoring only selects and rewords, so skill coverage can't go up; it can go down when a
    dropped bullet was the only place a skill appeared (`lost`). What should improve is the
    wording: skills written differently from the listing ("JS" vs "JavaScript").
    """

    skills_before: float | None  # 0-1, keyword coverage as scoring computes it
    skills_after: float | None
    lost: list[str]  # the listing's skills the tailored resume no longer shows
    wording_before: int  # skills worded differently from the listing
    wording_after: int


class Violation(BaseModel):
    """Something a reworded piece says that its source doesn't (FR-16). The piece is put back as
    the master has it, and the violation is reported."""

    ref: str  # the tailored piece: "E1.2" (a bullet's position now), "P1.1" or "summary"
    source: str | None  # the master piece it was compared with; None for the summary
    kind: str  # skill | number | claim | name | link | company | clause | title | character
    found: str  # what it added, e.g. "React" or "$50,000"
    message: str


class TailorResult(BaseModel):
    content: TailoredContent | None  # None when the reply had problems
    problems: list[Problem]
    # Found by the fabrication check and already reverted in `content`.
    violations: list[Violation] = []
    reply: TailorReply  # what the model chose, for debugging a rejected reply
    coverage: CoverageReport | None
    model: str
