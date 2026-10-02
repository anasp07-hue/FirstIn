"""The hand-labelled evaluation set (spec FR-13, Stage 4c).

`label-sheet` writes a YAML file of jobs for you to rate good / ok / bad (would you want to apply?).
The score is deliberately left out so it can't sway your judgment. `load_labels` reads it back.
"""

import random
from dataclasses import dataclass
from pathlib import Path

import yaml
from sqlmodel import Session, col, select

from app.models import Job, JobSourceLink, MatchScore

LABELS = ("good", "ok", "bad")
DESCRIPTION_CHARS = 1500

HEADER = """\
# Rate each job: set `label:` to good, ok or bad.
#   good = I'd want to apply     ok = maybe     bad = not for me
# Judge the job itself, not the score (it is hidden on purpose). Leave `label:` empty to skip one.
# Then run: uv run python -m app.scoring evaluate
"""


class LabelsError(Exception):
    """The labels file is missing or has a mistake; the message says what and where."""


@dataclass(frozen=True)
class Labelled:
    job_id: int
    label: str  # one of LABELS


def pick_sample(rows: list[tuple[int, int]], count: int, bins: int = 5, seed: int = 0) -> list[int]:
    """Choose `count` job ids from (job_id, total) rows, spread evenly over the score range.

    Sorting by score and drawing the same number from each equal-size bin means the set holds
    easy cases at both ends and the borderline ones in the middle, not just whatever is common.
    The seed makes the pick repeatable.
    """
    rng = random.Random(seed)
    ordered = [job_id for job_id, _ in sorted(rows, key=lambda row: (row[1], row[0]))]
    if count >= len(ordered):
        rng.shuffle(ordered)
        return ordered
    per_bin, extra = divmod(count, bins)
    size = len(ordered) / bins
    picked: list[int] = []
    for i in range(bins):
        chunk = ordered[round(i * size) : round((i + 1) * size)]
        picked += rng.sample(chunk, min(len(chunk), per_bin + (i < extra)))
    rng.shuffle(picked)  # so the file's order doesn't reveal the scores
    return picked


def write_sheet(session: Session, path: Path, count: int, seed: int = 0) -> int:
    """Write the label sheet. Returns how many jobs it holds. Open, scored jobs only."""
    rows = session.exec(
        select(Job.id, MatchScore.total)
        .join(MatchScore, col(MatchScore.job_id) == col(Job.id))
        .where(col(Job.closed_at).is_(None))
    ).all()
    ids = pick_sample(
        [(job_id, total) for job_id, total in rows if job_id is not None], count, seed=seed
    )
    entries = []
    for job_id in ids:
        job = session.get(Job, job_id)
        assert job is not None
        link = session.exec(select(JobSourceLink).where(JobSourceLink.job_id == job_id)).first()
        entries.append(
            {
                "job_id": job_id,
                "title": job.title,
                "company": job.company,
                "location": job.location,
                "url": link.url if link else None,
                "description": job.description[:DESCRIPTION_CHARS],
                "label": "",
            }
        )
    path.parent.mkdir(parents=True, exist_ok=True)
    body = yaml.safe_dump(entries, sort_keys=False, allow_unicode=True, width=100)
    if path.exists():  # --force: keep the labels you wrote by hand
        path.replace(path.with_name(path.name + ".bak"))
    temp = path.with_name(path.name + ".tmp")
    temp.write_text(HEADER + "\n" + body, encoding="utf-8")
    temp.replace(path)  # atomic: never a half-written sheet
    return len(entries)


def load_labels(path: Path) -> list[Labelled]:
    """Read the rated jobs; entries with an empty label are skipped."""
    if not path.exists():
        raise LabelsError(f"{path} doesn't exist.\n  fix: run `python -m app.scoring label-sheet`.")
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or []
    except yaml.YAMLError as error:
        raise LabelsError(f"{path} isn't valid YAML: {error}") from None
    if not isinstance(data, list):
        raise LabelsError(f"{path} should be a list of jobs.")
    out: list[Labelled] = []
    for entry in data:
        if not isinstance(entry, dict):
            raise LabelsError(
                f"{path}: every item should be a job with job_id and label: {entry!r}"
            )
        job_id, label = entry.get("job_id"), str(entry.get("label") or "").strip().lower()
        if not isinstance(job_id, int):
            raise LabelsError(f"{path}: an entry has no numeric job_id: {entry}")
        if label and label not in LABELS:
            raise LabelsError(
                f'{path}: job {job_id} has label "{label}"; use one of {", ".join(LABELS)}.'
            )
        if label:
            out.append(Labelled(job_id, label))
    return out
