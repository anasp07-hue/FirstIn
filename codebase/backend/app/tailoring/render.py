"""Tailored resumes as ATS-friendly DOCX and PDF files (spec FR-17).

An ATS turns the file into plain text before anyone reads it, so the layout stays parseable: one
column, standard section headings, one font family, no tables, images, text boxes, headers or
footers, and the contact details in the body (some parsers drop page headers). Within that it
follows a classic student resume: a serif font, the name and contact line centred, a thin rule
above each section, the organisation in bold with its dates on the right of the same line, the
role in italics below. Both formats are drawn from the same list of blocks, so they can't drift
apart.

Text is written as plain text: neither library is given markup to interpret, so "<b>" or "&" in a
bullet prints as written. Nothing is fetched. Only the master resume's own contact links are
clickable in the PDF (http, https, mailto), never text the model wrote.
"""

import io
import re
import unicodedata
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_TAB_ALIGNMENT
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.oxml.styles import CT_Style
from docx.oxml.text.paragraph import CT_P
from docx.shared import Mm, Pt, RGBColor
from fpdf import FPDF
from fpdf.enums import XPos, YPos

from app.config import SECTION_ORDER, SectionName
from app.resume.schema import MasterResume

FONTS = Path(__file__).parent / "fonts"
FONT = "LiberationSerif"  # metric-compatible with Times New Roman (SIL Open Font License, fonts/)
DOCX_FONT = "Times New Roman"  # DOCX names a font instead of embedding one; Word has this one
PageSize = Literal["letter", "a4"]
MARGIN_MM = 12.7  # half an inch
BULLET = "•"
SEPARATOR = " | "  # between the contact line's items
LINK_SCHEMES = ("http://", "https://", "mailto:")
# Characters XML (DOCX) can't hold: controls, U+FFFE/U+FFFF and lone surrogate halves.
CONTROL = re.compile("[\x00-\x08\x0b\x0c\x0e-\x1f\x7f\ufffe\uffff\ud800-\udfff]")
MAX_URL = 2000

# name: centred, bold · contact: centred · heading: bold, rule above · entry: organisation in
# bold, dates on the right · role: italic (title, degree, project link) · text · bullet (a skills
# bullet starts with a bold label).
Kind = Literal["name", "contact", "heading", "entry", "role", "text", "bullet"]


@dataclass(frozen=True)
class Block:
    kind: Kind
    text: str
    # For the contact line: (text, url or None) pieces, so the PDF can link the safe ones.
    parts: list[tuple[str, str | None]] = field(default_factory=list)
    right: str = ""  # an entry's dates, on the right of the same line
    label: str = ""  # a bullet's bold start ("Languages:"); `text` begins with it


def layout(resume: MasterResume, sections: Sequence[SectionName] = SECTION_ORDER) -> list[Block]:
    """The resume as blocks, top to bottom, with its sections in `sections` order."""
    blocks = [Block("name", resume.contact.name), _contact(resume)]
    for section in sections:
        blocks += SECTIONS[section](resume)
    return [_plain(block) for block in blocks]


def _summary(resume: MasterResume) -> list[Block]:
    return [Block("heading", "Summary"), Block("text", resume.summary)] if resume.summary else []


def _experience(resume: MasterResume) -> list[Block]:
    if not resume.experience:
        return []
    blocks = [Block("heading", "Experience")]
    for job in resume.experience:
        blocks.append(Block("entry", _comma(job.company, job.location), right=job.dates.raw))
        blocks.append(Block("role", job.title))
        blocks += [Block("bullet", bullet) for bullet in job.bullets]
    return blocks


def _projects(resume: MasterResume) -> list[Block]:
    if not resume.projects:
        return []
    blocks = [Block("heading", "Projects")]
    for project in resume.projects:
        dates = project.dates.raw if project.dates else ""
        blocks.append(Block("entry", project.name, right=dates))
        if project.link:
            blocks.append(Block("role", _shown(project.link)))
        blocks += [Block("bullet", bullet) for bullet in project.bullets]
    return blocks


def _education(resume: MasterResume) -> list[Block]:
    if not resume.education:
        return []
    blocks = [Block("heading", "Education")]
    for school in resume.education:
        blocks.append(
            Block("entry", _comma(school.school, school.location), right=school.dates.raw)
        )
        blocks.append(Block("role", school.degree))
        blocks += [Block("bullet", detail) for detail in school.details]
    return blocks


def _skills(resume: MasterResume) -> list[Block]:
    lines = [
        Block("bullet", f"{_label(category)}: {', '.join(items)}", label=f"{_label(category)}:")
        for category, items in resume.skills.items()
        if items
    ]
    return [Block("heading", "Skills"), *lines] if lines else []


def _certifications(resume: MasterResume) -> list[Block]:
    if not resume.certifications:
        return []
    return [Block("heading", "Certifications")] + [
        Block("bullet", certification) for certification in resume.certifications
    ]


SECTIONS: dict[SectionName, Callable[[MasterResume], list[Block]]] = {
    "summary": _summary,
    "experience": _experience,
    "projects": _projects,
    "education": _education,
    "skills": _skills,
    "certifications": _certifications,
}


def _contact(resume: MasterResume) -> Block:
    contact = resume.contact
    parts: list[tuple[str, str | None]] = []
    if contact.location:
        parts.append((contact.location, None))
    if contact.phone:
        parts.append((contact.phone, None))
    parts.append((contact.email, f"mailto:{contact.email}"))
    parts += [(_shown(link), _url(link)) for link in contact.links]
    return Block("contact", SEPARATOR.join(text for text, _ in parts), parts)


def _shown(link: str) -> str:
    """A link as resumes print it: "github.com/me", not "https://www.github.com/me/"."""
    shown = re.sub(r"^(https?://)?(www\.)?", "", link, flags=re.IGNORECASE).rstrip("/")
    return shown or link


def _url(link: str) -> str | None:
    """A clickable address for one of the user's own links, or None to show it as text."""
    if link.lower().startswith(LINK_SCHEMES):
        return link
    if re.fullmatch(r"[\w.-]+\.[a-z]{2,}(/\S*)?", link, re.IGNORECASE):
        return f"https://{link}"  # "github.com/me" as written in most resumes
    return None


def _label(category: str) -> str:
    """ "languages" -> "Languages"; a category the user capitalised stays as written."""
    return category[:1].upper() + category[1:]


def _comma(*parts: str | None) -> str:
    return ", ".join(part for part in parts if part)


def _plain(block: Block) -> Block:
    def clean(text: str) -> str:
        return " ".join(CONTROL.sub(" ", text).split())

    def clean_url(url: str | None) -> str | None:
        url = clean(url) if url else None
        return url if url and len(url) <= MAX_URL and " " not in url else None

    return Block(
        block.kind,
        clean(block.text),
        [(clean(t), clean_url(url)) for t, url in block.parts],
        clean(block.right),
        clean(block.label),
    )


def _after_label(block: Block) -> str | None:
    """A labelled bullet's text after its label, or None to draw the whole text plainly."""
    if block.label and block.text.startswith(block.label):
        return block.text[len(block.label) :]
    return None


# --- PDF ---

NAME_PT = 15.0
CONTACT_PT = 10.5
HEADING_PT = 11.5
BODY_PT = 10.5
LINE_MM = 4.4
RULE_GRAY = 160  # the line above each section heading
BULLET_INDENT_MM = 3
BULLET_TEXT_MM = 7  # where a bullet's text starts, from the margin (wrapped lines align here)
KEEP_WITH_HEADING_MM = 1.5 + 1 + 5.2 + 0.8 + 3 * LINE_MM  # rule, heading, entry, role, a line
KEEP_WITH_ENTRY_MM = 0.8 + 3 * LINE_MM  # entry, role, first bullet
# Every multi_cell passes align: fpdf2 justifies by default, which stretches the spaces.


def render_pdf(
    resume: MasterResume,
    page_size: PageSize = "letter",
    sections: Sequence[SectionName] = SECTION_ORDER,
) -> bytes:
    return bytes(_draw_pdf(resume, page_size, sections).output())


def pdf_pages(
    resume: MasterResume,
    page_size: PageSize = "letter",
    sections: Sequence[SectionName] = SECTION_ORDER,
) -> int:
    """How many pages the PDF runs to (tailoring fits a resume to `tailoring.max_pages`)."""
    return _draw_pdf(resume, page_size, sections).page_no()


def _draw_pdf(resume: MasterResume, page_size: PageSize, sections: Sequence[SectionName]) -> FPDF:
    pdf = FPDF(format=page_size)
    pdf.set_margins(MARGIN_MM, MARGIN_MM, MARGIN_MM)
    pdf.set_auto_page_break(True, margin=MARGIN_MM)
    pdf.add_font(FONT, "", str(FONTS / "LiberationSerif-Regular.ttf"))
    pdf.add_font(FONT, "B", str(FONTS / "LiberationSerif-Bold.ttf"))
    pdf.add_font(FONT, "I", str(FONTS / "LiberationSerif-Italic.ttf"))
    pdf.set_title(f"{resume.contact.name} resume")
    pdf.set_author(resume.contact.name)
    pdf.add_page()
    # fpdf2 pads text 1 mm inside each cell by default; without it, text lines up with the rules
    # and the right-aligned dates end exactly at the margin.
    pdf.c_margin = 0
    width = pdf.w - 2 * MARGIN_MM
    below = {"new_x": XPos.LMARGIN, "new_y": YPos.NEXT}

    for block in layout(resume, sections):
        if block.kind == "name":
            pdf.set_font(FONT, "B", NAME_PT)
            pdf.multi_cell(width, 6.5, block.text, align="C", **below)
        elif block.kind == "contact":
            pdf.set_font(FONT, "B", CONTACT_PT)
            _contact_pdf(pdf, block, width)
        elif block.kind == "heading":
            _keep_room(pdf, KEEP_WITH_HEADING_MM)  # never a rule or heading alone at the bottom
            pdf.ln(1.5)
            y = pdf.get_y()
            pdf.set_draw_color(RULE_GRAY)
            pdf.set_line_width(0.2)
            pdf.line(MARGIN_MM, y, MARGIN_MM + width, y)
            pdf.ln(1)
            pdf.set_font(FONT, "B", HEADING_PT)
            pdf.multi_cell(width, 5.2, block.text, **below, align="L")
        elif block.kind == "entry":
            _keep_room(pdf, KEEP_WITH_ENTRY_MM)  # an entry with its role and first line
            pdf.ln(0.8)
            pdf.set_font(FONT, "B", BODY_PT)
            _entry_pdf(pdf, block, width)
        elif block.kind == "role":
            pdf.set_font(FONT, "I", BODY_PT)
            pdf.multi_cell(width, LINE_MM, block.text, **below, align="L")
        elif block.kind == "bullet":
            _bullet_pdf(pdf, block, width)
        else:  # text
            pdf.set_font(FONT, "", BODY_PT)
            pdf.multi_cell(width, LINE_MM, block.text, **below, align="L")
    return pdf


def _keep_room(pdf: FPDF, needed_mm: float) -> None:
    """Start a new page unless `needed_mm` fits above the bottom margin."""
    if pdf.get_y() + needed_mm > pdf.page_break_trigger:
        pdf.add_page()


def _contact_pdf(pdf: FPDF, block: Block, width: float) -> None:
    """Centred, each line broken between items (never inside an address) and ending in "|", so
    the text reads back as one line would. An item wider than the page wraps from the margin."""
    lines: list[list[tuple[str, str | None]]] = [[]]
    for part in block.parts:
        candidate = SEPARATOR.join(text for text, _ in [*lines[-1], part]) + SEPARATOR
        if lines[-1] and pdf.get_string_width(candidate.rstrip()) > width:
            lines.append([])
        lines[-1].append(part)
    height = LINE_MM + 0.6
    for n, line in enumerate(lines, 1):
        end = "" if n == len(lines) else SEPARATOR.rstrip()
        total = pdf.get_string_width(SEPARATOR.join(text for text, _ in line) + end)
        pdf.set_x(MARGIN_MM + max(width - total, 0) / 2)
        for i, (text, url) in enumerate(line):
            if i:
                pdf.write(height, SEPARATOR)
            pdf.write(height, text, link=url or "")
        pdf.write(height, end)
        pdf.ln(height)
    pdf.ln(0.6)


def _entry_pdf(pdf: FPDF, block: Block, width: float) -> None:
    """The organisation on the left and its dates on the right of the same line. When both don't
    fit on one line, the dates go on their own line, so a parser never reads them mid-name."""
    gap = 4
    right = pdf.get_string_width(block.right) if block.right else 0.0
    if block.right and pdf.get_string_width(block.text) + gap + right <= width:
        pdf.cell(width - right, LINE_MM, block.text)
        pdf.cell(right, LINE_MM, block.right, align="R", new_x=XPos.LMARGIN, new_y=YPos.NEXT)
        return
    pdf.multi_cell(width, LINE_MM, block.text, new_x=XPos.LMARGIN, new_y=YPos.NEXT, align="L")
    if block.right:
        pdf.multi_cell(width, LINE_MM, block.right, align="R", new_x=XPos.LMARGIN, new_y=YPos.NEXT)


def _bullet_pdf(pdf: FPDF, block: Block, width: float) -> None:
    pdf.set_font(FONT, "", BODY_PT)
    pdf.set_x(MARGIN_MM + BULLET_INDENT_MM)
    pdf.cell(BULLET_TEXT_MM - BULLET_INDENT_MM, LINE_MM, BULLET)
    rest = _after_label(block)
    if rest is None:
        pdf.multi_cell(
            width - BULLET_TEXT_MM,
            LINE_MM,
            block.text,
            align="L",
            new_x=XPos.LMARGIN,
            new_y=YPos.NEXT,
        )
        return
    # write() wraps to the left margin: move it in for the bullet, so wrapped lines align.
    pdf.set_left_margin(MARGIN_MM + BULLET_TEXT_MM)
    pdf.set_font(FONT, "B", BODY_PT)
    pdf.write(LINE_MM, block.label)
    pdf.set_font(FONT, "", BODY_PT)
    pdf.write(LINE_MM, rest)
    pdf.set_left_margin(MARGIN_MM)
    pdf.ln(LINE_MM)


# --- DOCX ---

PAGE_MM = {"letter": (215.9, 279.4), "a4": (210.0, 297.0)}
RULE_HEX = "A0A0A0"
# What follows w:pBdr inside w:pPr (ECMA-376 CT_PPrBase), for inserting it in its place.
AFTER_BORDERS = (
    "w:shd", "w:tabs", "w:suppressAutoHyphens", "w:kinsoku", "w:wordWrap", "w:overflowPunct",
    "w:topLinePunct", "w:autoSpaceDE", "w:autoSpaceDN", "w:bidi", "w:adjustRightInd",
    "w:snapToGrid", "w:spacing", "w:ind", "w:contextualSpacing", "w:mirrorIndents",
    "w:suppressOverlap", "w:jc", "w:textDirection", "w:textAlignment", "w:textboxTightWrap",
    "w:outlineLvl", "w:divId", "w:cnfStyle", "w:rPr", "w:sectPr", "w:pPrChange",
)  # fmt: skip


def render_docx(
    resume: MasterResume,
    page_size: PageSize = "letter",
    sections: Sequence[SectionName] = SECTION_ORDER,
) -> bytes:
    doc = Document()
    # The template's own properties say "python-docx" and 2013; a recruiter's Word shows them.
    properties = doc.core_properties
    properties.author = properties.last_modified_by = resume.contact.name
    properties.title = f"{resume.contact.name} resume"
    properties.comments = properties.keywords = properties.subject = ""
    properties.created = properties.modified = datetime.now(UTC)
    section = doc.sections[0]
    section.page_width, section.page_height = (Mm(v) for v in PAGE_MM[page_size])
    for side in ("left_margin", "right_margin", "top_margin", "bottom_margin"):
        setattr(section, side, Mm(MARGIN_MM))
    text_width = section.page_width - section.left_margin - section.right_margin
    normal = doc.styles["Normal"]
    _docx_font(normal.element)
    normal.font.size = Pt(BODY_PT)
    normal.paragraph_format.space_after = Pt(0)
    heading = doc.styles["Heading 1"]
    _docx_font(heading.element)
    heading.font.size = Pt(HEADING_PT)
    heading.font.bold = True
    heading.font.color.rgb = RGBColor(0, 0, 0)
    heading.paragraph_format.space_before = Pt(6)
    heading.paragraph_format.space_after = Pt(1)

    for block in layout(resume, sections):
        if block.kind == "heading":
            # A real Heading 1, so parsers that read styles see the section.
            # The rule is on each paragraph, not the style: some importers drop style borders.
            _rule_above(doc.add_heading(block.text, level=1)._p)
        elif block.kind == "bullet":
            paragraph = doc.add_paragraph(style="List Bullet")
            rest = _after_label(block)
            if rest is None:
                paragraph.add_run(block.text)
            else:
                paragraph.add_run(block.label).bold = True
                paragraph.add_run(rest)
        elif block.kind == "entry":
            paragraph = doc.add_paragraph()
            paragraph.paragraph_format.space_before = Pt(3)
            paragraph.paragraph_format.keep_with_next = True
            paragraph.add_run(block.text).bold = True
            if block.right:
                paragraph.paragraph_format.tab_stops.add_tab_stop(
                    text_width, WD_TAB_ALIGNMENT.RIGHT
                )
                paragraph.add_run("\t" + block.right).bold = True
        else:
            paragraph = doc.add_paragraph()
            run = paragraph.add_run(block.text)
            if block.kind == "name":
                run.font.size = Pt(NAME_PT)
            elif block.kind == "contact":
                run.font.size = Pt(CONTACT_PT)
                paragraph.paragraph_format.space_after = Pt(2)
            run.bold = block.kind in ("name", "contact")
            run.italic = block.kind == "role"
            if block.kind == "role":  # a title stays on the page with its first bullet
                paragraph.paragraph_format.keep_with_next = True
            if block.kind in ("name", "contact"):
                paragraph.alignment = WD_ALIGN_PARAGRAPH.CENTER
    # The template's preview picture would show in Finder's Quick Look instead of this resume.
    package = doc.part.package
    for rel_id, rel in list(package.rels.items()):
        if rel.reltype.endswith("/thumbnail"):
            del package.rels[rel_id]
    out = io.BytesIO()
    doc.save(out)
    return out.getvalue()


def _docx_font(style: CT_Style) -> None:
    """Set the style's font for every script. The template's styles name theme fonts (Calibri,
    Calibri Light), and a theme font wins over a named one, so those are removed."""
    fonts = style.get_or_add_rPr().get_or_add_rFonts()
    for attribute in ("w:asciiTheme", "w:hAnsiTheme", "w:eastAsiaTheme", "w:cstheme"):
        fonts.attrib.pop(qn(attribute), None)
    for attribute in ("w:ascii", "w:hAnsi", "w:eastAsia", "w:cs"):
        fonts.set(qn(attribute), DOCX_FONT)


def _rule_above(paragraph: CT_P) -> None:
    """A thin grey line above the paragraph."""
    borders = OxmlElement("w:pBdr")
    top = OxmlElement("w:top")
    for key, value in (("w:val", "single"), ("w:sz", "4"), ("w:space", "4"), ("w:color", RULE_HEX)):
        top.set(qn(key), value)
    borders.append(top)
    # Word refuses a file whose paragraph properties are out of the schema's order.
    paragraph.get_or_add_pPr().insert_element_before(borders, *AFTER_BORDERS)


def download_name(name: str, company: str, title: str, extension: str) -> str:
    """ "Firstname_Lastname_Company_Title.pdf" (FR-17), for the file a recruiter receives.

    Company and title come from the listing, so the name keeps only letters and digits (accents
    folded to ASCII), each part capped: nothing a listing writes can become a path, a quote or a
    surprise in a mail client. Files on disk are named by ids, never by this.
    """
    parts = [_ascii_words(part)[:40] for part in (name, company, title)]
    stem = "_".join(part for part in parts if part)[:120] or "Resume"  # e.g. a name in Cyrillic
    return f"{stem}.{extension}"


# Letters NFKD doesn't split into a base letter and an accent.
ASCII_LETTERS = str.maketrans(
    {"Ł": "L", "ł": "l", "Ø": "O", "ø": "o", "Đ": "D", "đ": "d", "ß": "ss", "Æ": "AE",
     "æ": "ae", "Œ": "OE", "œ": "oe", "Þ": "Th", "þ": "th", "Ð": "D", "ð": "d"}
)  # fmt: skip


def _ascii_words(text: str) -> str:
    folded = unicodedata.normalize("NFKD", text.translate(ASCII_LETTERS))
    return "_".join(re.findall(r"[A-Za-z0-9]+", folded.encode("ascii", "ignore").decode()))
