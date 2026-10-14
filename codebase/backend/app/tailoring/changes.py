"""What tailoring changed, piece by piece (spec FR-18: a diff of changed bullets).

Each role's and project's pieces are listed as kept, reworded, put back (the fabrication check
reverted the model's wording) or left out, with their place in the master and in the tailored
resume. The list is stored with each saved version, so it keeps showing the master as it was
when the version was made. The dashboard, the `tailor` CLI and the eval report all read it.
"""

from typing import Literal

from pydantic import BaseModel

from app.resume.schema import MasterResume
from app.tailoring.types import TailorResult, Violation

Status = Literal["kept", "reworded", "reverted", "left_out"]


class Change(BaseModel):
    kind: Literal["bullet", "project"]
    heading: str  # "Software Engineer, Acme" for a role's bullets; the project's name
    status: Status
    source: str  # the master piece: "E1.3", "P2", "P2.1"
    was: int  # its place in the master (within its role, or among projects), from 1
    now: int | None  # its place in the tailored resume; None when left out
    before: str  # the master's text (a project's name for kind "project")
    after: str | None  # the tailored resume's text; None when left out
    wrote: str | None = None  # what the model wrote, when it was put back
    caught: list[Violation] = []  # why it was put back


def changes(result: TailorResult, master: MasterResume) -> list[Change]:
    """Empty when there's no tailored resume."""
    if result.content is None:
        return []
    content, origin = result.content, result.content.origin
    reply = result.reply
    written = {b.ref.strip(): b.text for p in [*reply.roles, *reply.projects] for b in p.bullets}
    caught: dict[str, list[Violation]] = {}
    for violation in result.violations:
        caught.setdefault(violation.ref, []).append(violation)

    out: list[Change] = []
    for i, job in enumerate(content.resume.experience, 1):
        heading = f"{job.title}, {job.company}"
        source_bullets = master.experience[i - 1].bullets
        out += _bullets(f"E{i}", heading, job.bullets, source_bullets, origin, written, caught)

    kept_projects = set()
    for n, project in enumerate(content.resume.projects, 1):
        source = origin[f"P{n}"]
        kept_projects.add(source)
        was = int(source[1:])
        out.append(
            Change(
                kind="project",
                heading=project.name,
                status="kept",
                source=source,
                was=was,
                now=n,
                before=project.name,
                after=project.name,
            )
        )
        source_bullets = master.projects[was - 1].bullets
        out += _bullets(
            f"P{n}", project.name, project.bullets, source_bullets, origin, written, caught
        )
    for i, project in enumerate(master.projects, 1):
        if f"P{i}" not in kept_projects:
            out.append(
                Change(
                    kind="project",
                    heading=project.name,
                    status="left_out",
                    source=f"P{i}",
                    was=i,
                    now=None,
                    before=project.name,
                    after=None,
                )
            )
    return out


def _bullets(
    prefix: str,
    heading: str,
    bullets: list[str],
    source_bullets: list[str],
    origin: dict[str, str],
    written: dict[str, str],
    caught: dict[str, list[Violation]],
) -> list[Change]:
    """A role's or project's bullets in their new order, then the ones left out."""
    out = []
    used = set()
    for j, text in enumerate(bullets, 1):
        ref, source = f"{prefix}.{j}", origin[f"{prefix}.{j}"]
        used.add(source)
        was = int(source.rpartition(".")[2])
        before = source_bullets[was - 1]
        status: Status = "reverted" if ref in caught else "kept" if text == before else "reworded"
        out.append(
            Change(
                kind="bullet",
                heading=heading,
                status=status,
                source=source,
                was=was,
                now=j,
                before=before,
                after=text,
                wrote=written.get(source) if status == "reverted" else None,
                caught=caught.get(ref, []),
            )
        )
    stem = origin.get(prefix, prefix)  # "P1" -> "P3" when the third project now comes first
    for j, text in enumerate(source_bullets, 1):
        if f"{stem}.{j}" not in used:
            out.append(
                Change(
                    kind="bullet",
                    heading=heading,
                    status="left_out",
                    source=f"{stem}.{j}",
                    was=j,
                    now=None,
                    before=text,
                    after=None,
                )
            )
    return out
