"""The prompt blocks 'Explain more' and auto-tailor share (spec FR-20).

Three fenced blocks: <resume> (each line starts with its id, so the model can cite or choose
lines by id), <analysis> (what the rules found) and <job_posting> (untrusted, capped). Every
block goes through `fenced()`, so text inside can't close a block early.
"""

import re

from app.llm.prompts import fenced
from app.resume.schema import MasterResume
from app.resume.units import ResumeUnit, resume_units
from app.scoring.sections import split_tiers
from app.tailoring.types import KeywordHit, TailoringGuide

MAX_POSTING_CHARS = 4000  # the description; title, company and location have their own caps
MAX_TITLE_CHARS = 200
MAX_FIELD_CHARS = 120
MAX_TOP_REFS = 8
# Links, email addresses (also "bob [at] evil.com") and bare domains ("evil.com/apply"): a reply
# has no reason to contain one, so one is a sign the posting steered the model.
# Quantifiers are bounded so a long run like "a.a.a.a..." can't make matching slow.
LINK = re.compile(
    r"https?://|www\.|\b[\w.+-]{1,64}\s*(?:@|\[at\]|\(at\))\s*[\w-]{1,63}\.\w"
    r"|\b[\w-]{1,63}\.(?:com|io|net|org|dev|ai|co|jobs|app|me|xyz|example)\b",
    re.IGNORECASE,
)


def prompt_units(resume: MasterResume, max_chars: int) -> list[ResumeUnit]:
    """The resume pieces that fit in `max_chars` of prompt, in resume order.

    When the resume is too long, the oldest roles' lines go first, then projects; the summary,
    skills and certifications always stay.
    """
    units = resume_units(resume)
    order = {"summary": 0, "skills": 1, "certification": 2, "project": 3, "experience": 4}
    by_priority = sorted(units, key=lambda u: order[u.section])  # stable: roles stay newest first
    kept: set[str] = set()
    size = 0
    for unit in by_priority:
        length = len(_line(unit)) + 1
        if size + length > max_chars:
            break
        kept.add(unit.ref)
        size += length
    return [u for u in units if u.ref in kept]


def resume_block(units: list[ResumeUnit]) -> str:
    return fenced("resume", "\n".join(_line(u) for u in units))


def _line(unit: ResumeUnit) -> str:
    if unit.section == "skills":
        text = f"{unit.label}: {unit.text.replace(chr(10), ', ')}"
    elif unit.section == "experience" and "." not in unit.ref:
        text = unit.label  # the role line: "Software Engineer at Acme"
    elif unit.section == "project" and "." not in unit.ref:
        text = f"Project: {unit.text}"
    else:
        text = unit.text.replace("\n", " ")
    return f"[{unit.ref}] {text}"


def analysis_block(guide: TailoringGuide, shown: set[str]) -> str:
    # Built by us from dictionary names and resume ids, so its vocabulary is bounded. Only ids the
    # model can see in <resume> are named.
    lines = []
    for tier, label in (("required", "Required"), ("nice", "Nice-to-have")):
        hits = [f"{hit.skill} ({_where(hit, shown)})" for hit in guide.matched if hit.tier == tier]
        lines.append(f"{label} skills the resume shows: {'; '.join(hits) or 'none'}")
    for diff in guide.wording:
        lines.append(
            f"Wording: the posting says {diff.listing_says!r}, "
            f"the resume says {', '.join(repr(f) for f in diff.resume_says)}"
        )
    # Most relevant first across roles and projects (stable: ties keep resume order).
    ranked = [(b.ref, b.relevance) for role in guide.bullets for b in role.bullets]
    ranked += [(p.ref, p.relevance) for p in guide.projects]
    ranked.sort(key=lambda item: -item[1])
    top = [ref for ref, _ in ranked if ref in shown][:MAX_TOP_REFS]
    lines.append(f"Most relevant resume lines: {', '.join(top) or 'none'}")
    return fenced("analysis", "\n".join(lines))


def _where(hit: KeywordHit, shown: set[str]) -> str:
    """Where the resume shows a skill: the role and project lines by id, or "skills list only".

    A skill only in the skills list is something the candidate knows, not something their work
    shows, so it mustn't be tied to a project or role in the tailored resume.
    """
    work = [
        loc.ref
        for loc in hit.found_in
        if loc.section in ("experience", "project", "certification") and loc.ref in shown
    ]
    if work:
        return "in " + ", ".join(work)
    if any(loc.section == "summary" for loc in hit.found_in):
        return "summary and skills list only"
    return "skills list only"


def posting_block(title: str, company: str, location: str | None, description: str) -> str:
    # Benefits, EEO and "about us" sections are dropped: no use here, and they cost time.
    body = "\n".join(s.text for s in split_tiers(description) if s.tier != "ignore")
    # Every field comes from the listing, so all of them go inside the fence, and each is capped:
    # an over-long prompt makes Ollama drop its start, system prompt first.
    return fenced(
        "job_posting",
        f"Title: {title[:MAX_TITLE_CHARS]}\n"
        f"Company: {company[:MAX_FIELD_CHARS]}\n"
        f"Location: {(location or 'not stated')[:MAX_FIELD_CHARS]}\n\n"
        f"{body[:MAX_POSTING_CHARS]}",
    )


def three_blocks(
    guide: TailoringGuide,
    units: list[ResumeUnit],
    title: str,
    company: str,
    location: str | None,
    description: str,
) -> str:
    """The user prompt: <resume>, <analysis>, <job_posting>."""
    return "\n\n".join(
        [
            resume_block(units),
            analysis_block(guide, {u.ref for u in units}),
            posting_block(title, company, location, description),
        ]
    )
