"""The master resume as a flat list of pieces, each with a stable id.

Scoring asks "which skills does the resume show?"; the tailoring guide also asks "where?". Both
read the same pieces, so they can't disagree. The ids are short enough to put in a prompt and
cite back: "E1" is the first role's title, "E1.2" its second bullet, "P1" the first project.
"""

from dataclasses import dataclass
from typing import Literal

from app.resume.schema import MasterResume

Section = Literal["summary", "experience", "project", "skills", "certification"]


@dataclass(frozen=True)
class ResumeUnit:
    ref: str  # "summary", "E1", "E1.2", "P1", "P1.1", "skills.languages", "C1"
    section: Section
    label: str  # where it is, for people: "Software Engineer at Acme, bullet 2"
    text: str


def resume_units(resume: MasterResume) -> list[ResumeUnit]:
    """Every piece scoring reads, in resume order. Education isn't scanned for skills."""
    units: list[ResumeUnit] = []
    if resume.summary:
        units.append(ResumeUnit("summary", "summary", "Summary", resume.summary))
    for i, job in enumerate(resume.experience, 1):
        role = f"{job.title} at {job.company}"
        units.append(ResumeUnit(f"E{i}", "experience", role, job.title))
        for j, bullet in enumerate(job.bullets, 1):
            units.append(ResumeUnit(f"E{i}.{j}", "experience", f"{role}, bullet {j}", bullet))
    for i, project in enumerate(resume.projects, 1):
        units.append(ResumeUnit(f"P{i}", "project", project.name, project.name))
        for j, bullet in enumerate(project.bullets, 1):
            label = f"{project.name}, bullet {j}"
            units.append(ResumeUnit(f"P{i}.{j}", "project", label, bullet))
    for category, items in resume.skills.items():
        text = "\n".join(items)
        units.append(ResumeUnit(f"skills.{category}", "skills", f"Skills: {category}", text))
    for i, certification in enumerate(resume.certifications, 1):
        units.append(ResumeUnit(f"C{i}", "certification", "Certifications", certification))
    return units


def piece_texts(resume: MasterResume) -> dict[str, str]:
    """The pieces a tailored resume is chosen from, by id: every role bullet, every project (its
    name and bullets together) and every project bullet."""
    texts = {u.ref: u.text for u in resume_units(resume)}
    pieces: dict[str, str] = {}
    for i, job in enumerate(resume.experience, 1):
        for j in range(1, len(job.bullets) + 1):
            pieces[f"E{i}.{j}"] = texts[f"E{i}.{j}"]
    for i, project in enumerate(resume.projects, 1):
        refs = [f"P{i}.{j}" for j in range(1, len(project.bullets) + 1)]
        pieces[f"P{i}"] = " ".join([texts[f"P{i}"], *(texts[r] for r in refs)])
        pieces.update({ref: texts[ref] for ref in refs})
    return pieces
