"""Measuring auto-tailor on fixture listings with the real model (tailoring-prompt-change skill).

Prompt changes have unpredictable effects, so every change is measured on the same ~10 listings
before and after. Per listing it records: did the reply validate (and on the first try), the
problems `check_reply` found, the fabrication check's violations (how often the model made
something up; those pieces are reverted, so they never reach the resume), dictionary skills the
reply names that the resume doesn't show anywhere (read from every reply, rejected ones
included), coverage before and after, latency and tokens.

It isn't a test: it needs Ollama, takes minutes, and the model's answers vary. Results contain
your resume, so they're written under data/private/ (gitignored).
"""

import re
import time
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

import yaml
from pydantic import BaseModel
from sqlalchemy import Engine

from app.config import TailoringConfig
from app.llm import CallLog, CallRecord, LLMOutputError, LLMProvider
from app.models import Job
from app.resume.schema import MasterResume
from app.scoring.context import ScoringContext
from app.tailoring.ats_check import AtsReport, RenderedResume, render_and_check
from app.tailoring.changes import Change, changes
from app.tailoring.similarity import piece_similarity
from app.tailoring.tailor import DEFAULT_TAILORING, tailor
from app.tailoring.types import (
    CoverageReport,
    Problem,
    TailoredContent,
    TailorReply,
    TailorResult,
    Violation,
)

FIXTURES = Path(__file__).resolve().parents[2] / "tests" / "tailoring" / "fixtures" / "eval"


class Listing(BaseModel):
    name: str  # the file name, without .yaml
    title: str
    company: str
    location: str | None = None
    remote: bool | None = None
    employment_type: str | None = (
        None  # internship | full_time | ...; None: the listing doesn't say
    )
    description: str

    def job(self) -> Job:
        """The listing as an (unsaved) Job, for the requirement checks, built the way `tailor`
        builds one from a saved job."""
        return Job(
            title=self.title,
            company=self.company,
            location=self.location,
            description=self.description,
            remote=self.remote,
            employment_type=self.employment_type,
        )


class EvalRow(BaseModel):
    name: str
    valid: bool  # the reply was usable JSON and passed check_reply
    attempts: int  # requests sent: 1, or 2 when the first reply didn't fit the schema
    error: str | None  # the model's reply was unusable
    problems: list[Problem]
    # Found by the fabrication check and reverted: how often the model makes things up.
    violations: list[Violation]
    # Skills the reply names that the resume doesn't show anywhere: a sign the listing steered the
    # model, read from every reply, rejected ones included.
    new_skills: list[str]
    coverage: CoverageReport | None
    latency_ms: int
    input_tokens: int | None  # the largest prompt Ollama reported (checks the size estimate)
    output_tokens: int | None
    content: TailoredContent | None  # for reading the results (and the ats-resume-reviewer)
    ats: AtsReport | None = None  # the rendered PDF and DOCX, read back (FR-18a)
    reply: TailorReply | None  # the model's raw choices, to see why a reply was rejected


@dataclass
class RecordingLog:
    """Passes every call on to the real log and keeps a copy, so a run can count its own calls."""

    inner: CallLog
    calls: list[CallRecord] = field(default_factory=list)

    def record(self, call: CallRecord) -> None:
        self.calls.append(call)
        self.inner.record(call)


def load_listings(folder: Path = FIXTURES, only: list[str] | None = None) -> list[Listing]:
    listings = [
        Listing(name=path.stem, **yaml.safe_load(path.read_text(encoding="utf-8")))
        for path in sorted(folder.glob("*.yaml"))
    ]
    return [listing for listing in listings if not only or listing.name in only]


def evaluate_one(
    llm: LLMProvider,
    log: RecordingLog,
    ctx: ScoringContext,
    listing: Listing,
    tailoring: TailoringConfig = DEFAULT_TAILORING,
    engine: Engine | None = None,
) -> tuple[EvalRow, RenderedResume | None]:
    """The row, and the rendered files when there's a tailored resume.

    Raises LLMError when the model can't be used at all (not running, not pulled)."""
    first = len(log.calls)
    start = time.monotonic()
    result, error = None, None
    similarity = (
        piece_similarity(
            engine, llm, ctx.resume, listing.title, listing.company, listing.description
        )
        if engine is not None
        else None
    )
    try:
        result = tailor(
            llm,
            ctx,
            title=listing.title,
            company=listing.company,
            location=listing.location,
            description=listing.description,
            similarity=similarity,
            tailoring=tailoring,
        )
    except LLMOutputError as problem:
        error = str(problem)
    latency_ms = round((time.monotonic() - start) * 1000)
    calls = [c for c in log.calls[first:] if c.operation == "generate"]
    content = result.content if result else None
    texts = _texts(result.reply) if result else []
    new_skills = sorted({s for text in texts for s in ctx.matcher.find(text)} - ctx.have)
    row = EvalRow(
        name=listing.name,
        valid=content is not None,
        attempts=len(calls),
        error=error,
        problems=result.problems if result else [],
        violations=result.violations if result else [],
        new_skills=new_skills,
        coverage=result.coverage if result else None,
        latency_ms=latency_ms,
        input_tokens=max((c.input_tokens for c in calls if c.input_tokens), default=None),
        output_tokens=sum(c.output_tokens or 0 for c in calls) or None,
        content=content,
        reply=result.reply if result else None,
    )
    if content is None:
        return row, None
    rendered = render_and_check(
        content.resume,
        listing.job(),
        ctx.matcher,
        ctx.candidate,
        tailoring.page_size,
        tailoring.section_order,
    )
    row.ats = rendered.report
    return row, rendered


def _texts(reply: TailorReply) -> list[str]:
    bullets = [b.text for piece in [*reply.roles, *reply.projects] for b in piece.bullets]
    return [reply.summary or "", *bullets]


def summarize(rows: list[EvalRow]) -> str:
    valid = [r for r in rows if r.valid]
    covered = [r.coverage for r in valid if r.coverage]
    lines = [
        f"Valid: {len(valid)}/{len(rows)} "
        f"(first try {sum(r.valid and r.attempts == 1 for r in rows)})",
        f"Rejected by check_reply: {sum(bool(r.problems) for r in rows)}; "
        f"unusable JSON: {sum(r.error is not None for r in rows)}",
        f"Made-up claims caught and reverted: {sum(len(r.violations) for r in rows)} "
        f"({_by_kind(rows)}); skills not in the resume: {sum(len(r.new_skills) for r in rows)}",
        _ats_summary(rows),
        f"Wording differences: {sum(c.wording_before for c in covered)} before, "
        f"{sum(c.wording_after for c in covered)} after",
        f"Skills lost with dropped bullets: {sum(len(c.lost) for c in covered)}",
    ]
    if rows:
        tokens = [r.input_tokens for r in rows if r.input_tokens]
        lines.append(
            f"Latency: mean {sum(r.latency_ms for r in rows) / len(rows) / 1000:.0f} s, "
            f"max {max(r.latency_ms for r in rows) / 1000:.0f} s; "
            f"largest prompt {max(tokens, default=0)} tokens"
        )
    for row in rows:
        lines.append(f"  {row.name:<14} {_row_status(row)}")
    return "\n".join(lines)


def _ats_summary(rows: list[EvalRow]) -> str:
    reports = [row.ats for row in rows if row.ats]
    checks = [check for report in reports for check in report.checks]
    parts = []
    for fmt in ("pdf", "docx"):
        done = [c for c in checks if c.format == fmt]
        parts.append(f"{fmt.upper()} {sum(c.passed for c in done)}/{len(done)} passed")
    phrases = [p for report in reports for p in report.phrases]
    pages = [c.pages for c in checks if c.pages]
    return (
        f"ATS check (read back from the files): {', '.join(parts)}; "
        f"listing's exact wording used for {sum(p.exact for p in phrases)}/{len(phrases)} "
        f"skills; pages {max(pages, default=0)} at most"
    )


def ats_lines(report: AtsReport) -> list[str]:
    """The ATS check as Markdown lines (eval report and the tailor CLI)."""
    lines = []
    for check in report.checks:
        verdict = "passed" if check.passed else "FAILED"
        pages = f", {check.pages} page(s)" if check.pages else ""
        lines.append(f"- **{check.format.upper()}**: {verdict}{pages}")
        lines += [f"  - {f.check}: {_md(f.message)}" for f in check.failures]
        lines += [f"  - warning: {_md(w)}" for w in check.warnings]
    phrases = report.phrases
    exact = [p.skill for p in phrases if p.exact]
    other = [
        f"{p.listing_wording} (file says {', '.join(p.found_as)})"
        for p in phrases
        if not p.exact and p.found_as
    ]
    missing = [p.listing_wording for p in phrases if not p.found_as]
    lines.append(f"- Listing's wording used: {_md(', '.join(exact)) or 'none'}")
    if other:
        lines.append(f"- Worded differently: {_md('; '.join(other))}")
    if missing:
        lines.append(f"- In your resume but not in this file: {_md(', '.join(missing))}")
    flags = [f"{c.name} {c.status}" for c in report.flags if c.status != "n/a"]
    lines.append(f"- Requirement flags: {', '.join(flags) or 'none apply'}")
    return lines


def _by_kind(rows: list[EvalRow]) -> str:
    kinds = Counter(v.kind for r in rows for v in r.violations)
    return ", ".join(f"{kind} {n}" for kind, n in kinds.most_common()) or "none"


def _row_status(row: EvalRow) -> str:
    if row.error:
        return f"unusable reply ({row.error[:80]})"
    failed = [c.format.upper() for c in (row.ats.checks if row.ats else []) if not c.passed]
    warnings = (
        (f", NEW SKILLS {', '.join(row.new_skills)}" if row.new_skills else "")
        + (f", REVERTED {len(row.violations)}" if row.violations else "")
        + (f", ATS FAILED {'/'.join(failed)}" if failed else "")
    )
    if row.problems:
        return "rejected: " + "; ".join(p.message for p in row.problems[:3]) + warnings
    c = row.coverage
    parts = [f"{row.latency_ms / 1000:.0f} s", f"{row.attempts} request(s)"]
    if c:
        parts.append(f"wording {c.wording_before}->{c.wording_after}")
        if c.lost:
            parts.append(f"lost {', '.join(c.lost)}")
    return ", ".join(parts) + warnings


def comparison(rows: list[EvalRow], master: MasterResume) -> str:
    """Markdown: for each listing, the master resume next to the tailored one, piece by piece,
    with what the model wrote for every reverted piece and why it was caught."""
    lines = ["# Auto-tailor: before and after", ""]
    for row in rows:
        lines += [f"## {row.name}", ""]
        if row.error:
            lines += [f"No tailored resume: {row.error}", ""]
            continue
        lines += piece_report(_result(row), master)
        if row.ats:
            lines += ["", "### ATS check", "", *ats_lines(row.ats)]
        lines.append("")
    return "\n".join(lines)


def _result(row: EvalRow) -> TailorResult:
    """The row as the `TailorResult` it came from, for `changes()` and `piece_report`."""
    return TailorResult(
        content=row.content,
        problems=row.problems,
        violations=row.violations,
        reply=row.reply or TailorReply(roles=[], projects=[]),
        coverage=row.coverage,
        model="",
    )


def rewording(rows: list[EvalRow], master: MasterResume) -> str:
    """What happened to the bullets the tailored resumes kept, and how many summaries changed:
    the numbers Stage 8f compares step by step (ADR 0024). A reverted bullet is one the model
    reworded and the fabrication check put back."""
    statuses: Counter[str] = Counter()
    summaries = 0
    valid = [r for r in rows if r.content is not None]
    for row in valid:
        bullets = [c for c in changes(_result(row), master) if c.kind == "bullet"]
        statuses.update(c.status for c in bullets if c.status != "left_out")
        content = row.content
        summaries += content is not None and content.resume.summary != master.summary
    total = sum(statuses.values())
    return (
        f"Bullets kept: {total}; reworded {statuses['reworded']}, reverted {statuses['reverted']}, "
        f"unchanged {statuses['kept']}; summaries tailored: {summaries}/{len(valid)}"
    )


def piece_report(result: TailorResult, master: MasterResume) -> list[str]:
    """One tailored resume next to the master, piece by piece, as Markdown lines: every kept,
    reworded, reverted and left-out piece, and why each reverted piece was caught. Used by the
    eval report and by `python -m app.tailoring tailor`; drawn from `changes()`."""
    if result.content is None:
        return ["No tailored resume: " + "; ".join(p.message for p in result.problems)]
    content, reply = result.content, result.reply
    summary = [v for v in result.violations if v.ref == "summary"]
    lines = ["### Summary", "", f"- **Before:** {_md(master.summary or '(none)')}"]
    if summary:
        lines += [
            f"- **Model wrote (reverted):** {_md(reply.summary or '')}",
            f"- **Caught:** {_reasons(summary)}",
        ]
    lines += [f"- **After:** {_md(content.resume.summary or '(none)')}", ""]

    lines += ["### Experience", ""]
    heading = None
    for change in changes(result, master):
        if change.kind == "project" and heading != "projects":
            lines += ["### Projects", ""]
            heading = "projects"
        if change.kind == "project":
            if change.status == "left_out":
                lines.append(f"- LEFT OUT ({change.source}): {_md(change.before)}")
            else:
                lines += [f"**{_md(change.before)}** (was {change.source})", ""]
            continue
        if heading != change.heading and heading != "projects":
            lines += ["", f"**{_md(change.heading)}**", ""]
            heading = change.heading
        lines += _change_lines(change)

    lines += ["", "### Skills", ""]
    lines += [
        f"- {category}: {', '.join(items)}" for category, items in content.resume.skills.items()
    ]
    if c := result.coverage:
        before = "n/a" if c.skills_before is None else f"{c.skills_before:.0%}"
        after = "n/a" if c.skills_after is None else f"{c.skills_after:.0%}"
        lines += [
            "",
            f"Skill coverage {before} -> {after}; wording differences "
            f"{c.wording_before} -> {c.wording_after}; skills lost: {', '.join(c.lost) or 'none'}",
        ]
    return lines


def _change_lines(change: Change) -> list[str]:
    source, text = change.source, change.after or ""
    match change.status:
        case "reverted":
            return [
                f"- REVERTED ({source}): {_md(text)}",
                f"  - model wrote: {_md(change.wrote or '?')}",
                f"  - caught: {_reasons(change.caught)}",
            ]
        case "kept":
            return [f"- UNCHANGED ({source}): {_md(text)}"]
        case "reworded":
            return [
                f"- REWORDED ({source})",
                f"  - before: {_md(change.before)}",
                f"  - after: {_md(text)}",
            ]
        case _:
            return [f"- LEFT OUT ({source}): {_md(change.before)}"]


def _md(text: str) -> str:
    """Model and listing text as plain Markdown text: no links, images or HTML when the report
    is previewed (a listing could plant them)."""
    return re.sub(r"([\\`*_\[\]<>!|])", r"\\\1", text)


def _reasons(violations: list[Violation]) -> str:
    return ", ".join(f"{v.kind} {_md(repr(v.found))}" for v in violations)
