"""The shapes the tailoring guide produces (spec FR-13b, FR-13c)."""

from typing import Literal

from pydantic import BaseModel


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
    relevance: int  # 2 per required skill + 1 per nice-to-have


class RoleBullets(BaseModel):
    ref: str  # "E1"
    role: str  # "Software Engineer at Acme"
    bullets: list[RankedBullet]  # most relevant first


class RankedProject(BaseModel):
    ref: str
    name: str
    position: int
    skills: list[str]
    relevance: int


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
