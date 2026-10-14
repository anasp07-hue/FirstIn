"""Plain text out of a resume file, as a text-based ATS parser sees it.

A PDF that looks right can still read badly: two columns come out interleaved, icon fonts come out
as "(cid:12)", a scan has no text at all. Reading the text layer back is the only way to know.

Files are untrusted in Stage 12 (uploads), so there are size, page and unzipped-size limits
already. Stage 12 must add the rest of FR-18g before taking uploads (ADR 0021): PDF parsing in a
separate process killed after ~10 s, with memory and CPU limits, because pdfminer doesn't limit
how far a compressed stream expands. Never render uploaded pages to images (pypdfium2).
"""

import io
import zipfile
from typing import Literal

import pdfplumber
from docx import Document
from pydantic import BaseModel

MAX_BYTES = 5 * 1024 * 1024
MAX_PAGES = 10
MAX_UNZIPPED_BYTES = 20 * 1024 * 1024
MAX_RATIO = 100  # a real DOCX compresses about 3-10x


class ExtractionError(Exception):
    """The file couldn't be read as a resume; the message says why, without quoting the file."""


class ExtractedText(BaseModel):
    format: Literal["pdf", "docx"]
    lines: list[str]  # in reading order, blank lines dropped
    pages: int | None  # None for DOCX: pages are decided by whatever opens it

    @property
    def text(self) -> str:
        return "\n".join(self.lines)


def extract_pdf(data: bytes) -> ExtractedText:
    _check_size(data)
    if not data.startswith(b"%PDF-"):
        raise ExtractionError("not a PDF file")
    try:
        with pdfplumber.open(io.BytesIO(data)) as pdf:
            if len(pdf.pages) > MAX_PAGES:
                raise ExtractionError(f"over {MAX_PAGES} pages")
            lines = [
                line.strip()
                for page in pdf.pages
                for line in (page.extract_text() or "").splitlines()
                if line.strip()
            ]
            return ExtractedText(format="pdf", lines=lines, pages=len(pdf.pages))
    except ExtractionError:
        raise
    except Exception as error:  # pdfminer raises many types on a broken file
        raise ExtractionError(f"the PDF couldn't be read ({type(error).__name__})") from None


def extract_docx(data: bytes) -> ExtractedText:
    _check_size(data)
    _check_unzipped(data)
    try:
        doc = Document(io.BytesIO(data))
        lines = [p.text.strip() for p in doc.paragraphs if p.text.strip()]
    except Exception as error:  # not a zip, not a Word document, ...
        raise ExtractionError(f"the DOCX couldn't be read ({type(error).__name__})") from None
    return ExtractedText(format="docx", lines=lines, pages=None)


def _check_unzipped(data: bytes) -> None:
    """A DOCX is a zip, and python-docx reads each part whole into memory. A small file can
    unzip to gigabytes (a *zip bomb*), so the unzipped size is checked before it's opened."""
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            unzipped = sum(info.file_size for info in archive.infolist())
    except zipfile.BadZipFile:
        raise ExtractionError("the DOCX couldn't be read (not a zip)") from None
    if unzipped > MAX_UNZIPPED_BYTES or unzipped > MAX_RATIO * max(len(data), 1):
        raise ExtractionError("the DOCX unzips to too much data")


def _check_size(data: bytes) -> None:
    if len(data) > MAX_BYTES:
        raise ExtractionError(f"over {MAX_BYTES // (1024 * 1024)} MB")
