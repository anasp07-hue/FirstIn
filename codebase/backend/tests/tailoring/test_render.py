"""Rendering (FR-17) and the ATS round-trip check (FR-18a): write the files, read them back."""

import hashlib
import io
import re
import zipfile
from collections.abc import Callable
from pathlib import Path

import pytest
from docx import Document

from app.ats.extract import (
    MAX_BYTES,
    ExtractedText,
    ExtractionError,
    extract_docx,
    extract_pdf,
)
from app.resume.schema import MasterResume
from app.tailoring import render
from app.tailoring.ats_check import AtsCheck, RenderedResume, ats_check, render_and_check
from app.tailoring.render import (
    PageSize,
    download_name,
    layout,
    pdf_pages,
    render_docx,
    render_pdf,
)
from tests.scoring.helpers import make_ctx, make_job
from tests.tailoring.test_guide import listing, resume

FONT_SHA256 = {
    "LiberationSerif-Regular.ttf": (
        "058ea80864aef09a23f45cbec2bb5400bc3dfbdea01c3f10538a21fcb497fb74"
    ),
    "LiberationSerif-Bold.ttf": "d754ba427cfe0bca54ae052384baa8f842da5bd6550ad4da024ac441e7a7d5ce",
    "LiberationSerif-Italic.ttf": (
        "0e3dea9f8d613e006ccfa62201f33e265d19167bd0907725c3e145368b04fc2e"
    ),
}


def check(extracted: ExtractedText, cv: MasterResume | None = None) -> AtsCheck:
    cv = cv or resume()
    return ats_check(extracted, cv, layout(cv))


def rendered(cv: MasterResume | None = None) -> RenderedResume:
    cv = cv or resume()
    ctx = make_ctx(cv)
    job = make_job(title="Data Engineer Intern", description=listing("headings"))
    return render_and_check(cv, job, ctx.matcher, ctx.candidate, "letter")


@pytest.mark.parametrize("page_size", ["letter", "a4"])
def test_both_formats_round_trip(page_size: PageSize) -> None:
    cv = resume()
    pdf = extract_pdf(render_pdf(cv, page_size))
    docx = extract_docx(render_docx(cv, page_size))
    for extracted in (pdf, docx):
        result = check(extracted)
        assert result.passed, result.failures
    assert pdf.pages == 1
    assert pdf.lines[0] == "Jordan Example"  # the name first, in the body


def test_pdf_pages_counts_what_render_pdf_draws() -> None:
    short = resume()
    lines = [f"Shipped feature number {n} for a large internal platform team" for n in range(12)]
    roles = [
        {"company": f"Co{n}", "title": "Dev", "dates": "2020", "bullets": lines} for n in range(6)
    ]
    long = resume(experience=roles)
    assert pdf_pages(short) == extract_pdf(render_pdf(short)).pages == 1
    assert pdf_pages(long) == extract_pdf(render_pdf(long)).pages > 1


def test_sections_use_standard_headings_in_order() -> None:
    headings = [b.text for b in layout(resume()) if b.kind == "heading"]
    assert headings == ["Summary", "Experience", "Projects", "Education", "Skills"]
    docx = Document(io.BytesIO(render_docx(resume())))
    assert [p.text for p in docx.paragraphs if p.style.name == "Heading 1"] == headings
    # One column, nothing a parser could skip.
    assert not docx.tables and not docx.inline_shapes
    assert not any(p.text for p in docx.sections[0].header.paragraphs)


def test_names_beyond_basic_latin_survive() -> None:
    cv = resume(contact={"name": "Łukasz Zoë Иван", "email": "l@example.com"})
    for extracted in (extract_pdf(render_pdf(cv)), extract_docx(render_docx(cv))):
        assert extracted.lines[0] == "Łukasz Zoë Иван"
        assert check(extracted, cv).passed


def test_markup_and_control_characters_are_plain_text() -> None:
    bullets = ["Wrote <b>bold</b> & **stars** [link](http://x.example)", "Tab\x0bhere"]
    job = {"company": "Acme", "title": "Dev", "dates": "2020", "bullets": bullets}
    cv = resume(experience=[job])
    text = extract_pdf(render_pdf(cv)).text
    assert "Wrote <b>bold</b> & **stars** [link](http://x.example)" in text
    assert "Tab here" in text  # the control character is gone, not written into the file
    assert "Wrote <b>bold</b>" in extract_docx(render_docx(cv)).text


def test_only_the_users_own_contact_links_are_clickable() -> None:
    cv = resume(
        contact={
            "name": "Jordan Example",
            "email": "j@example.com",
            "links": ["github.com/jordan", "javascript:alert(1)"],
        }
    )
    links = re.findall(rb"/URI \((.*?)\)", render_pdf(cv))
    assert links == [b"mailto:j@example.com", b"https://github.com/jordan"]


def test_entries_put_dates_on_the_same_line_unless_the_name_is_too_long() -> None:
    short = {"company": "Acme", "title": "Dev", "dates": "Jun 2022 – Present", "bullets": ["x"]}
    long = {**short, "company": "The Very Long Name of an Employer " * 4}
    cv = resume(experience=[short, long])
    lines = extract_pdf(render_pdf(cv)).lines
    assert "Acme Jun 2022 – Present" in lines
    assert "Dev" in lines  # the title, on its own line below
    assert lines.count("Jun 2022 – Present") == 1  # the long name's dates got their own line
    for extracted in (extract_pdf(render_pdf(cv)), extract_docx(render_docx(cv))):
        assert check(extracted, cv).passed


def test_sections_follow_the_configured_order() -> None:
    order = ["education", "experience", "projects", "skills", "summary", "certifications"]
    cv = resume(
        education=[{"school": "State U", "degree": "B.S. CS", "dates": "2018 – 2022"}],
        certifications=["AWS Cloud Practitioner"],
    )
    headings = [b.text for b in layout(cv, order) if b.kind == "heading"]
    assert headings == [
        "Education",
        "Experience",
        "Projects",
        "Skills",
        "Summary",
        "Certifications",
    ]
    for extracted in (
        extract_pdf(render_pdf(cv, "letter", order)),
        extract_docx(render_docx(cv, "letter", order)),
    ):
        assert ats_check(extracted, cv, layout(cv, order)).passed


def test_a_page_never_ends_with_a_heading_or_an_entry() -> None:
    import pdfplumber

    # 15 one-bullet roles: without the check, page 1 ends on the Projects heading.
    line = ["Shipped a feature for a large internal platform team"]
    roles = [
        {"company": f"Company {n}", "title": "Dev", "dates": "2020 – 2021", "bullets": line}
        for n in range(15)
    ]
    cv = resume(experience=roles)
    with pdfplumber.open(io.BytesIO(render_pdf(cv))) as pdf:
        pages = [page.extract_text().splitlines() for page in pdf.pages]
    assert len(pages) > 1
    for page in pages[:-1]:
        last = page[-1]
        assert last not in {"Experience", "Projects", "Dev"}, last
        assert not last.startswith("Company "), last


def test_section_order_must_name_every_section_once() -> None:
    from app.config import TailoringConfig

    with pytest.raises(ValueError, match="exactly once"):
        TailoringConfig(section_order=["education", "experience"])
    with pytest.raises(ValueError):
        TailoringConfig(
            section_order=["education", "education", "experience", "projects", "skills", "summary"]
        )


def test_a_long_contact_line_breaks_between_items_and_still_reads_back() -> None:
    links = [f"https://www.example.com/a-fairly-long-profile-path-{n}" for n in range(4)]
    cv = resume(contact={"name": "Jordan Example", "email": "j@example.com", "links": links})
    extracted = extract_pdf(render_pdf(cv))
    contact = [line for line in extracted.lines[1:4] if "example.com" in line]
    assert len(contact) > 1  # it wrapped
    assert all(line.endswith("|") for line in contact[:-1])
    assert "www." not in extracted.text and "https://" not in extracted.text  # shown short
    assert check(extracted, cv).passed


def test_skills_lines_keep_their_label() -> None:
    lines = extract_pdf(render_pdf(resume())).lines
    assert any(line.startswith("• Languages: SQL, TypeScript") for line in lines)


def test_missing_and_reordered_text_fails_the_check() -> None:
    good = extract_pdf(render_pdf(resume()))
    dropped = ExtractedText(
        format="pdf", lines=[line for line in good.lines if "help desk" not in line], pages=1
    )
    assert [f.check for f in check(dropped).failures] == ["missing"]
    swapped = list(good.lines)
    i, j = swapped.index("Experience"), swapped.index("Projects")
    swapped[i], swapped[j] = swapped[j], swapped[i]
    failures = check(ExtractedText(format="pdf", lines=swapped, pages=1)).failures
    assert "order" in {f.check for f in failures}


def test_contact_lost_in_a_page_header_fails() -> None:
    good = extract_pdf(render_pdf(resume()))
    moved = ExtractedText(format="pdf", lines=[*good.lines[2:], *good.lines[:2]], pages=1)
    assert "contact" in {f.check for f in check(moved).failures}


def test_garbage_characters_fail_and_long_files_warn() -> None:
    good = extract_pdf(render_pdf(resume()))
    garbled = ExtractedText(format="pdf", lines=[*good.lines, "(cid:12)(cid:13)"], pages=3)
    result = check(garbled)
    assert "garbage" in {f.check for f in result.failures}
    assert result.warnings == ["3 pages; most recruiters expect 1-2"]


def test_the_listings_exact_wording_is_reported() -> None:
    # headings.txt says "PostgreSQL"; a resume that only says "Postgres" isn't an exact match.
    projects = [{"name": "Stream", "bullets": ["Python service reading Postgres"]}]
    cv = resume(
        experience=[{"company": "Acme", "title": "Dev", "dates": "2020", "bullets": ["Docs"]}],
        projects=projects,
        skills={"languages": ["Python"]},
    )
    phrases = {p.skill: p for p in rendered(cv).report.phrases}
    assert phrases["Python"].exact
    postgres = phrases["PostgreSQL"]
    assert (postgres.exact, postgres.listing_wording, postgres.found_as) == (
        False,
        "PostgreSQL",
        ["Postgres"],
    )


def test_requirement_flags_come_from_the_stage_4_checks() -> None:
    names = [flag.name for flag in rendered().report.flags]
    assert {"years", "degree", "location", "work authorization"} <= set(names)


def test_render_and_check_does_both() -> None:
    result = rendered()
    assert result.pdf and result.pdf.startswith(b"%PDF-")
    assert result.docx and result.docx.startswith(b"PK")
    assert [c.format for c in result.report.checks] == ["pdf", "docx"]
    assert result.report.passed


def test_a_file_that_fails_to_render_is_a_failed_check_not_a_crash(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def broken(data: bytes) -> ExtractedText:
        raise ExtractionError("over 10 pages")

    monkeypatch.setattr("app.tailoring.ats_check.extract_pdf", broken)
    result = rendered()
    assert result.pdf is None and result.docx  # the DOCX is still made
    [pdf, docx] = result.report.checks
    assert (pdf.passed, pdf.failures[0].check) == (False, "render")
    assert docx.passed
    assert result.report.phrases  # read from the DOCX instead


def test_a_heading_must_come_back_as_a_whole_line() -> None:
    # "Skills" also starts a later line; losing the heading line must still fail.
    good = extract_pdf(render_pdf(resume()))
    lines = [line for line in good.lines if line != "Skills"]
    lines.append("Skills recap: none")
    failures = check(ExtractedText(format="pdf", lines=lines, pages=1)).failures
    assert any(f.check == "missing" and "heading" in f.message for f in failures)


def test_wraps_and_long_links_broken_at_the_margin_still_match() -> None:
    link = "github.com/jordan/a-really-long-repository-name-for-a-project"
    projects = [{"name": "Stream", "link": link, "bullets": ["Built machine learning pipelines"]}]
    cv = resume(projects=projects)
    good = extract_pdf(render_pdf(cv))
    lines = []
    for line in good.lines:  # simulate a narrower page: wrap the bullet and break the link
        if line.startswith(link):
            lines += [link[:30], link[30:]]
        elif "machine learning" in line:
            lines += [line.split(" learning")[0], "learning pipelines"]
        else:
            lines.append(line)
    assert check(ExtractedText(format="pdf", lines=lines, pages=1), cv).passed


def test_dates_are_checked_as_read_back() -> None:
    good = extract_pdf(render_pdf(resume()))
    garbled = [line.replace("Jun 2022", "Jun 2O22") for line in good.lines]
    failures = check(ExtractedText(format="pdf", lines=garbled, pages=1)).failures
    assert any(f.check == "date" for f in failures)


def test_docx_metadata_is_the_users_not_the_librarys() -> None:
    properties = Document(io.BytesIO(render_docx(resume()))).core_properties
    assert properties.author == "Jordan Example"
    assert properties.created and properties.created.year >= 2026


def test_characters_xml_cant_hold_dont_break_the_docx() -> None:
    cv = resume(summary="Backend\ufffeengineer\uffff who likes data.")
    assert "Backend engineer who likes data." in extract_docx(render_docx(cv)).text


def test_a_docx_that_unzips_to_too_much_is_refused() -> None:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("word/document.xml", "0" * (30 * 1024 * 1024))
    with pytest.raises(ExtractionError, match="unzips to too much"):
        extract_docx(buffer.getvalue())


def test_the_vendored_fonts_are_the_upstream_release() -> None:
    # Liberation Serif 2.1.5 (github.com/liberationfonts/liberation-fonts), see ADR 0021.
    fonts = Path(render.__file__).parent / "fonts"
    digests = {
        name: hashlib.sha256((fonts / name).read_bytes()).hexdigest()
        for name in sorted(path.name for path in fonts.glob("*.ttf"))
    }
    assert digests == FONT_SHA256


@pytest.mark.parametrize(
    ("data", "reader", "message"),
    [
        (b"not a pdf", extract_pdf, "not a PDF"),
        (b"%PDF-1.7 broken", extract_pdf, "couldn't be read"),
        (b"not a zip", extract_docx, "couldn't be read"),
        (b"%PDF-" + b"0" * MAX_BYTES, extract_pdf, "over 5 MB"),
    ],
)
def test_unreadable_files_are_clear_errors(
    data: bytes, reader: Callable[[bytes], ExtractedText], message: str
) -> None:
    with pytest.raises(ExtractionError, match=message):
        reader(data)


def test_download_names_are_safe() -> None:
    assert (
        download_name("Łukasz Zoë", "Acme Inc.", "Software Engineer Intern, Backend", "pdf")
        == "Lukasz_Zoe_Acme_Inc_Software_Engineer_Intern_Backend.pdf"
    )
    assert download_name("Jo", '../../etc"; rm', "<script>", "docx") == "Jo_etc_rm_script.docx"
    assert download_name("Иван", "Яндекс", "Разработчик", "pdf") == "Resume.pdf"


def test_the_docx_has_no_template_preview() -> None:
    names = zipfile.ZipFile(io.BytesIO(render_docx(resume()))).namelist()
    assert not [name for name in names if "thumbnail" in name]
