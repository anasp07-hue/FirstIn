"""Checking the model's tailoring choices, then building the tailored resume from them (FR-15).

The model answers with resume ids ("keep E1.3 first, worded like this"). `check_reply` checks the
*structure* of those choices: every id is real, was shown to the model, sits under its own role or
project, and is used once; no role is dropped; texts aren't empty or bloated. Any problem rejects
the whole reply: silently repairing it would hide how well the prompt works.

`assemble` then builds a full `MasterResume`. Contact details, education, certifications, and
every company, title, date and location come from the master resume, never from the model. The
skills section is the guide's rule-based order (ADR 0019).

Whether the *reworded text* says anything new (a number, a skill, an employer, a link) is the
fabrication check's job (`fabrication.py`); it compares each piece with its source through `origin`.
"""

import re
import unicodedata

from app.resume.schema import MasterResume
from app.resume.units import resume_units
from app.tailoring.types import (
    BulletOut,
    Problem,
    SkillCategoryOrder,
    TailoredContent,
    TailorReply,
)

ROLE = re.compile(r"E\d+")
PROJECT = re.compile(r"P\d+")
BULLET = re.compile(r"[EP]\d+\.\d+")
BULLET_CHARS = 300  # a reworded bullet may be this long, or 1.5x its source if that's longer
SUMMARY_CHARS = 600
GROWTH = 1.5
# Default-ignorable characters that render as nothing (on top of the unprintable ones).
INVISIBLE = re.compile("[\u034f\u115f\u1160\u3164\ufe00-\ufe0f\uffa0\U000e0100-\U000e01ef]")
REF_CHARS = 20  # refs come from the model; keep a garbage one from flooding a message


def check_reply(reply: TailorReply, master: MasterResume, shown: set[str]) -> list[Problem]:
    """Everything structurally wrong with `reply`; empty means it can be assembled.

    `shown` is the ids the model was shown; only those can be chosen.
    """
    known = {u.ref: u.text for u in resume_units(master)}
    problems: list[Problem] = []
    used: set[str] = set()

    def problem(kind: str, ref: str, message: str) -> None:
        problems.append(Problem(kind=kind, ref=ref[:REF_CHARS], message=message))

    def claim(ref: str, pattern: re.Pattern[str], what: str) -> bool:
        if not pattern.fullmatch(ref) or ref not in known:
            problem("unknown_ref", ref, f"{ref[:REF_CHARS]!r} isn't a {what} in your resume")
        elif ref not in shown:
            problem("not_shown", ref, f"{ref} wasn't shown to the model")
        elif ref in used:
            problem("duplicate", ref, f"{ref} is used more than once")
        else:
            used.add(ref)
            return True
        return False

    def check_text(ref: str, text: str, source: str, limit: int) -> None:
        clean = _clean(text)
        if not clean:
            problem("empty", ref, f"{ref} is empty")
        elif len(clean) > max(limit, GROWTH * len(source)):
            problem("too_long", ref, f"{ref} grew to {len(clean)} characters")

    def check_bullets(parent: str, bullets: list[BulletOut]) -> None:
        for bullet in bullets:
            ref = bullet.ref.strip()
            if ref.rpartition(".")[0] != parent:
                problem("wrong_parent", ref, f"{ref[:REF_CHARS]!r} isn't a bullet of {parent}")
            elif claim(ref, BULLET, "bullet"):
                check_text(ref, bullet.text, known[ref], BULLET_CHARS)
        if not bullets and f"{parent}.1" in known:
            problem("empty", parent, f"every bullet of {parent} was dropped")

    for role in reply.roles:
        ref = role.ref.strip()
        if claim(ref, ROLE, "role"):
            check_bullets(ref, role.bullets)
    for ref in known:
        if ROLE.fullmatch(ref) and ref in shown and ref not in used:
            problem("missing_role", ref, f"{ref} was left out; every role stays")
    for project in reply.projects:
        ref = project.ref.strip()
        if claim(ref, PROJECT, "project"):
            check_bullets(ref, project.bullets)
    if reply.summary is not None and _clean(reply.summary):  # blank: keep the master's summary
        check_text("summary", reply.summary, master.summary or "", SUMMARY_CHARS)
    return problems


def _clean(text: str) -> str:
    """One line of plain text in one canonical form.

    NFKC turns look-alike compatibility forms into their plain letters ("ｃｏｍ" -> "com",
    "．" -> "."), so the fabrication check compares what the reader sees. Control and invisible
    characters are dropped: python-docx can't write the first, and the second (zero-width,
    variation selectors, U+034F) can hide inside a word ("Le\u034fd") to dodge a check.
    """
    text = unicodedata.normalize("NFKC", text)
    kept = (ch for ch in text if (ch.isprintable() or ch.isspace()) and not INVISIBLE.match(ch))
    return " ".join("".join(kept).split())


def assemble(
    reply: TailorReply,
    master: MasterResume,
    shown: set[str],
    skills_order: list[SkillCategoryOrder],
    rank: dict[str, float] | None = None,
) -> TailoredContent:
    """The tailored resume. Raises ValueError if `check_reply` finds problems in `reply`.

    `rank` (relevance per master id) decides the order of what's kept: most relevant first within
    each role, and among projects (ADR 0023). Without it, the reply's order stands. Roles and
    projects the model wasn't shown (cut for length) are kept as written.
    """
    if check_reply(reply, master, shown):
        raise ValueError("only a reply without problems can be assembled; run check_reply first")
    if rank is not None:
        reply = _ordered(reply, rank)
    origin: dict[str, str] = {}
    chosen_roles = {role.ref.strip(): role for role in reply.roles}
    experience = []
    for i, job in enumerate(master.experience, 1):
        ref = f"E{i}"
        origin[ref] = ref
        role = chosen_roles.get(ref)
        bullets = _bullets(ref, ref, role.bullets if role else None, job.bullets, origin)
        experience.append(job.model_copy(update={"bullets": bullets}))

    chosen_projects = {project.ref.strip(): project for project in reply.projects}
    order = [*chosen_projects] + [
        f"P{i}" for i in range(1, len(master.projects) + 1) if f"P{i}" not in shown
    ]
    projects = []
    for n, source in enumerate(order, 1):
        project = master.projects[int(source[1:]) - 1]
        origin[f"P{n}"] = source
        picked = chosen_projects.get(source)
        bullets = _bullets(
            f"P{n}", source, picked.bullets if picked else None, project.bullets, origin
        )
        projects.append(project.model_copy(update={"bullets": bullets}))

    summary = _clean(reply.summary or "") or master.summary
    resume = master.model_copy(
        update={
            "summary": summary,
            "experience": experience,
            "projects": projects,
            "skills": {c.category: list(c.items) for c in skills_order},
            "application_info": None,
        }
    )
    return TailoredContent(resume=resume, origin=origin)


def _ordered(reply: TailorReply, rank: dict[str, float]) -> TailorReply:
    """`reply` with each piece's bullets, and the projects, most relevant first. Python's sort is
    stable, so pieces that rank the same keep the reply's order."""

    def key(ref: str) -> float:
        return -rank.get(ref.strip(), 0.0)

    def by_rank(bullets: list[BulletOut]) -> list[BulletOut]:
        return sorted(bullets, key=lambda b: key(b.ref))

    return reply.model_copy(
        update={
            "roles": [r.model_copy(update={"bullets": by_rank(r.bullets)}) for r in reply.roles],
            "projects": sorted(
                (p.model_copy(update={"bullets": by_rank(p.bullets)}) for p in reply.projects),
                key=lambda p: key(p.ref),
            ),
        }
    )


def _bullets(
    ref: str,
    source: str,
    chosen: list[BulletOut] | None,
    original: list[str],
    origin: dict[str, str],
) -> list[str]:
    """The piece's bullets, recording where each came from. `chosen` None: kept as written."""
    if chosen is None:
        origin.update({f"{ref}.{j}": f"{source}.{j}" for j in range(1, len(original) + 1)})
        return list(original)
    origin.update({f"{ref}.{n}": b.ref.strip() for n, b in enumerate(chosen, 1)})
    return [_clean(b.text) for b in chosen]
