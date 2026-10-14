"""The FR-18a ATS check: read the rendered file back as a parser would and compare (a round trip).

A file can look right and still read wrong. So after rendering, the text is extracted the way a
text-based ATS does (app/ats/extract.py) and checked against what was drawn:
- every heading, role, date, bullet and skills line comes back, in the same order (headings and
  the name as whole lines, so "Skills" inside a later sentence doesn't count);
- the name and email are at the top of the body, not lost in a page header;
- every role's and school's dates read back as written, and parse as dates;
- nothing extracts as garbage ("(cid:12)", "�").

It also reports, once per resume, the listing's skills the resume shows and whether the file uses
the listing's exact wording (ATS searches are often exact: "Postgres" doesn't find "PostgreSQL"),
and the Stage 4 requirement checks.
"""

import re
from collections.abc import Sequence
from typing import Literal

from pydantic import BaseModel

from app.ats.extract import ExtractedText, ExtractionError, extract_docx, extract_pdf
from app.config import SECTION_ORDER, SectionName
from app.models import Job
from app.resume.dates import DateParseError, parse_date_range
from app.resume.schema import MasterResume
from app.scoring.requirements import Candidate, run_checks
from app.scoring.skills import SkillMatcher
from app.scoring.types import Check
from app.tailoring.guide import build_guide
from app.tailoring.render import Block, PageSize, layout, render_docx, render_pdf

CONTACT_LINES = 4  # the name and email must be within the first lines of the text
MAX_PAGES = 2
GARBAGE = ("(cid:", "�")
# A word this long with no spaces (a URL) may be broken at the margin without a hyphen.
BREAKABLE = 25
WHOLE_LINE = {"name", "heading"}
WHAT = {
    "name": "name",
    "contact": "contact line",
    "heading": "section heading",
    "entry": "employer, project or school",
    "role": "job title, degree or link",
    "text": "line",
    "bullet": "bullet",
}


class AtsFailure(BaseModel):
    check: str  # missing | order | contact | date | garbage | render
    message: str


class PhraseCheck(BaseModel):
    skill: str
    tier: Literal["required", "nice"]
    listing_wording: str  # how the listing writes it
    exact: bool  # the file uses the listing's wording
    found_as: list[str]  # how the file writes it, if at all


class AtsCheck(BaseModel):
    """What one file reads back as."""

    format: Literal["pdf", "docx"]
    passed: bool  # no failures (warnings don't fail it)
    failures: list[AtsFailure]
    warnings: list[str]
    pages: int | None


class AtsReport(BaseModel):
    checks: list[AtsCheck]  # PDF first, then DOCX
    phrases: list[PhraseCheck]  # read from the PDF, the file you'd send
    flags: list[Check]

    @property
    def passed(self) -> bool:
        return all(check.passed for check in self.checks)


class RenderedResume(BaseModel):
    """A tailored resume as files, each read back and checked. A file that failed to render is
    None, and its check says why."""

    pdf: bytes | None
    docx: bytes | None
    report: AtsReport


def render_and_check(
    resume: MasterResume,
    job: Job,
    matcher: SkillMatcher,
    candidate: Candidate,
    page_size: PageSize,
    sections: Sequence[SectionName] = SECTION_ORDER,
) -> RenderedResume:
    blocks = layout(resume, sections)
    files: dict[str, bytes | None] = {}
    checks: list[AtsCheck] = []
    texts: list[ExtractedText] = []
    formats = (("pdf", render_pdf, extract_pdf), ("docx", render_docx, extract_docx))
    for fmt, render, extract in formats:
        try:
            data = render(resume, page_size, sections)
            extracted = extract(data)
        except (ExtractionError, ValueError, RuntimeError, OSError) as error:
            # A file that can't be made or read back is a failed check, not a crash: the
            # tailored resume and the other format are still worth keeping.
            files[fmt] = None
            failure = AtsFailure(check="render", message=f"couldn't render or read back: {error}")
            checks.append(
                AtsCheck(format=fmt, passed=False, failures=[failure], warnings=[], pages=None)
            )
            continue
        files[fmt] = data
        texts.append(extracted)
        checks.append(ats_check(extracted, resume, blocks))
    phrases = _phrases(texts[0], resume, job.description, matcher) if texts else []
    report = AtsReport(checks=checks, phrases=phrases, flags=run_checks(job, candidate))
    return RenderedResume(pdf=files["pdf"], docx=files["docx"], report=report)


def ats_check(extracted: ExtractedText, resume: MasterResume, blocks: list[Block]) -> AtsCheck:
    """`resume` is what was rendered into the file `extracted` came from, as `blocks` (its
    `layout`, in the section order it was drawn with)."""
    failures = _round_trip(extracted, resume, blocks)
    warnings = []
    if extracted.pages is not None and extracted.pages > MAX_PAGES:
        warnings.append(f"{extracted.pages} pages; most recruiters expect 1-2")
    return AtsCheck(
        format=extracted.format,
        passed=not failures,
        failures=failures,
        warnings=warnings,
        pages=extracted.pages,
    )


def _round_trip(
    extracted: ExtractedText, resume: MasterResume, blocks: list[Block]
) -> list[AtsFailure]:
    text = "\n".join(_flat(line) for line in extracted.lines)
    failures: list[AtsFailure] = []
    position = 0
    # An entry's dates sit on the right of its line: they read back right after it.
    pieces: list[tuple[str, Block]] = []
    for block in blocks:
        if block.text:
            pieces.append((WHAT[block.kind], block))
        if block.right:
            pieces.append(("dates", Block("text", block.right)))
    for what, piece in pieces:
        pattern = _pattern(piece)
        found = pattern.search(text, position)
        if found:
            position = found.end()
        elif pattern.search(text):
            failures.append(AtsFailure(check="order", message=f"a {what} reads out of order"))
        else:
            failures.append(
                AtsFailure(
                    check="missing", message=f"a {what} doesn't come back: {piece.text[:60]!r}"
                )
            )

    top = "\n".join(extracted.lines[:CONTACT_LINES])
    for label, value in (("name", resume.contact.name), ("email", resume.contact.email)):
        if not _pattern(Block("text", value)).search(top):
            failures.append(
                AtsFailure(check="contact", message=f"the {label} isn't at the top of the text")
            )

    # The dates as read back from the file, not as the resume has them.
    dates = [job.dates.raw for job in resume.experience]
    dates += [school.dates.raw for school in resume.education]
    for raw in dates:
        if not (found := _pattern(Block("text", raw)).search(text)):
            failures.append(AtsFailure(check="date", message=f"{raw!r} doesn't read back"))
            continue
        try:
            parse_date_range(_flat(found.group(0)))
        except DateParseError:
            failures.append(AtsFailure(check="date", message=f"{raw!r} doesn't read as dates"))

    if any(mark in extracted.text for mark in GARBAGE):
        failures.append(AtsFailure(check="garbage", message="some characters extract as garbage"))
    return failures


def _pattern(block: Block) -> re.Pattern[str]:
    """`block.text` as it may read back: any line wraps between words, and a long word (a URL)
    broken at the margin. A heading or the name must be a whole line."""
    words = []
    for word in block.text.split():
        if len(word) > BREAKABLE:
            words.append("\\n?".join(re.escape(ch) for ch in word))
        else:
            words.append(re.escape(word))
    body = r"\s+".join(words)
    if block.kind in WHOLE_LINE:
        return re.compile(rf"(?m)^{body}$")
    return re.compile(body)


def _phrases(
    extracted: ExtractedText, resume: MasterResume, description: str, matcher: SkillMatcher
) -> list[PhraseCheck]:
    text = _flat(extracted.text)  # a skill wrapped across lines still counts
    checks = []
    for hit in build_guide(description, resume, matcher).matched:
        forms = _distinct(matcher.skill(hit.skill).forms_in(text))
        checks.append(
            PhraseCheck(
                skill=hit.skill,
                tier=hit.tier,
                listing_wording=hit.listing_wording,
                exact=any(f.casefold() == hit.listing_wording.casefold() for f in forms),
                found_as=forms,
            )
        )
    return checks


def _distinct(forms: list[str]) -> list[str]:
    """Each form once, ignoring case ("Cybersecurity" and "cybersecurity" are one), first kept."""
    seen: dict[str, str] = {}
    for form in forms:
        seen.setdefault(form.casefold(), form)
    return list(seen.values())


def _flat(text: str) -> str:
    """Whitespace collapsed to single spaces."""
    return " ".join(text.split())
