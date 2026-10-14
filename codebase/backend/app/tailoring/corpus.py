"""The fabrication check measured on hand-labelled rewrites, with no model (Stage 8f-1, ADR 0024).

The eval shows what the checker reverts, not whether it was right to. Here each rewrite is
labelled by reading its source (`tests/tailoring/fixtures/rewrites.yaml`), so the checker gets two
numbers:
- *recall*: the share of unsafe rewrites it flags. Anything short of 100 % lets a fabrication
  through.
- *precision*: the share of flagged rewrites that were unsafe. The rest are false alarms that
  revert honest rewording.
A change to the checker is judged on these, never on how many more rewrites get through.
"""

from collections import Counter
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel

from app.resume.schema import MasterResume
from app.scoring.skills import SkillMatcher
from app.tailoring.fabrication import check_fabrication
from app.tailoring.types import TailoredContent, Violation

CORPUS = Path(__file__).resolve().parents[2] / "tests" / "tailoring" / "fixtures" / "rewrites.yaml"


class CorpusCase(BaseModel):
    id: str
    source: str  # the bullet reworded: "E1.2", "P3.1"
    text: str
    expect: Literal["safe", "unsafe"]
    category: str
    why: str
    known: Literal["missed", "false_alarm"] | None = None  # today's checker disagrees


class Corpus(BaseModel):
    company: str
    title: str
    resume: MasterResume
    cases: list[CorpusCase]


class CaseResult(BaseModel):
    case: CorpusCase
    violations: list[Violation]

    @property
    def flagged(self) -> bool:
        return bool(self.violations)

    @property
    def correct(self) -> bool:
        return self.flagged == (self.case.expect == "unsafe")


def load_corpus(path: Path = CORPUS) -> Corpus:
    return Corpus.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")))


def check_case(corpus: Corpus, case: CorpusCase, matcher: SkillMatcher) -> CaseResult:
    """The resume with `case.source` reworded as `case.text`, run through the fabrication check."""
    master = corpus.resume
    kind, _, position = case.source.partition(".")
    index, bullet = int(kind[1:]) - 1, int(position) - 1
    pieces = master.experience if kind.startswith("E") else master.projects
    bullets = list(pieces[index].bullets)
    bullets[bullet] = case.text
    changed = [*pieces]
    changed[index] = pieces[index].model_copy(update={"bullets": bullets})
    field = "experience" if kind.startswith("E") else "projects"
    content = TailoredContent(
        resume=master.model_copy(update={field: changed}), origin=_same_ids(master)
    )
    violations = check_fabrication(content, master, matcher, corpus.company, corpus.title)
    return CaseResult(case=case, violations=violations)


def _same_ids(master: MasterResume) -> dict[str, str]:
    """Every role, project and bullet mapped to itself: the corpus never reorders."""
    origin: dict[str, str] = {}
    for prefix, pieces in (("E", master.experience), ("P", master.projects)):
        for i, piece in enumerate(pieces, 1):
            origin[f"{prefix}{i}"] = f"{prefix}{i}"
            for j in range(1, len(piece.bullets) + 1):
                origin[f"{prefix}{i}.{j}"] = f"{prefix}{i}.{j}"
    return origin


def run_corpus(matcher: SkillMatcher, path: Path = CORPUS) -> list[CaseResult]:
    corpus = load_corpus(path)
    return [check_case(corpus, case, matcher) for case in corpus.cases]


def report(results: list[CaseResult]) -> str:
    """Precision, recall, and every case the checker gets wrong, by category."""
    unsafe = [r for r in results if r.case.expect == "unsafe"]
    flagged = [r for r in results if r.flagged]
    caught = [r for r in unsafe if r.flagged]
    recall = len(caught) / len(unsafe) if unsafe else 1.0
    precision = len(caught) / len(flagged) if flagged else 1.0
    missed = [r for r in unsafe if not r.flagged]
    alarms = [r for r in results if r.case.expect == "safe" and r.flagged]
    lines = [
        f"Cases: {len(results)} ({len(unsafe)} unsafe, {len(results) - len(unsafe)} safe)",
        f"Recall: {recall:.0%} ({len(caught)}/{len(unsafe)} unsafe rewrites caught)",
        f"Precision: {precision:.0%} ({len(caught)}/{len(flagged)} flagged rewrites were unsafe)",
        f"Missed by category: {_by_category(missed)}",
        f"False alarms by category: {_by_category(alarms)}",
    ]
    for title, rows in (("Missed (unsafe, passed):", missed), ("False alarms:", alarms)):
        if rows:
            lines.append(title)
        for row in rows:
            reasons = ", ".join(f"{v.kind} {v.found!r}" for v in row.violations)
            caught = f" [{reasons}]" if reasons else ""
            lines.append(f"  {row.case.id:<28} {row.case.why}{caught}")
    return "\n".join(lines)


def _by_category(results: list[CaseResult]) -> str:
    counts = Counter(r.case.category for r in results)
    return ", ".join(f"{name} {n}" for name, n in counts.most_common()) or "none"
