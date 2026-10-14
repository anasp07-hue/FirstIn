# 0021. Rendering tailored resumes, and checking what an ATS reads back

Date: 2026-10-12 (design revised 2026-10-14, see "Revision")
Status: Accepted (Stage 8d)

## Context
FR-17 asks for ATS-friendly DOCX and PDF files: single column, standard headings, no tables, images
or columns, a standard font, and filenames like `Firstname_Lastname_Company_Title.pdf`.

FR-18a asks for a check after rendering: extract the text as a parser would, and verify that the
headings, contact details, dates and bullets come back intact and in order. It should also report
coverage in the listing's exact wording and the requirement flags.

ADR 0018 puts the extraction in `app/ats/`, with `pdfplumber`, so that the Stage 12 scanner
reuses it.

Two constraints from the 8b and 8c security reviews:
- tailored text may contain anything a listing managed to get past the checks;
- rendering must not interpret markup, fetch anything, or link model text.

## Decision
- **One layout, two writers.** `layout(resume)` (`app/tailoring/render.py`) turns a `MasterResume`
  into blocks: name, contact line, then the sections in `tailoring.section_order` (default
  Summary, Experience, Projects, Education, Skills, Certifications). `render_pdf` and `render_docx` both draw those blocks, so the formats can't
  drift. The same function renders the master resume.
- **The layout is deliberately plain:**
  - one column, one font;
  - no tables, images, text boxes, headers or footers;
  - contact details in the body;
  - section headings as words (and as real `Heading 1` styles in the DOCX);
  - dates as the user wrote them.
- **PDF with `fpdf2`** (pure Python, LGPL-3.0). Text is written with `multi_cell`/`write` and no
  markup mode, so "<b>" or "&" in a bullet prints literally. The DOCX uses `python-docx` (MIT);
  lxml escapes the text.
- **Font: Liberation Serif, vendored** in `app/tailoring/fonts/` (Regular, Bold and Italic,
  ~1.1 MB, SIL Open Font License, license file alongside). Liberation Sans until the revision.
  - Upstream: release 2.1.5 of github.com/liberationfonts/liberation-fonts (the archive linked
    from the release notes). A test asserts every vendored file's SHA-256.
  - It is metric-compatible with Times New Roman, an ATS-safe font, and it covers Latin, Greek
    and Cyrillic, so names like "Łukasz", "Zoë" and "Иван" render and extract.
  - It works the same on every machine and in Docker later.
  - The DOCX names Times New Roman, because Word substitutes fonts and doesn't embed them.
- **Links.** Only the master's own contact links become clickable in the PDF, and only as
  `mailto:`, `http(s)://`, or a bare domain such as "github.com/me" (made `https://`). Anything
  else ("javascript:...") stays plain text. Model text is never linked. Nothing is fetched while
  rendering.
- **Characters XML can't hold become spaces** before writing: controls, U+FFFE/U+FFFF and lone
  surrogate halves. One of them in reworded text would otherwise crash the DOCX writer.
- **Link addresses** are cleaned the same way and capped at 2,000 characters. A test checks that a
  tailored resume's contact links are always the master's.
- **The DOCX properties are the user's** (author, title, created now), not the template's
  "python-docx" from 2013.
- **Page size is a setting:** `tailoring.page_size` in `config.yaml` (`letter` or `a4`).
- **Files.**
  - The `tailor` CLI writes `generated/job-<id>/<timestamp>.pdf|.docx` (gitignored, folder 0700),
    named by ids, never by listing text.
  - Files are created exclusively with mode 0600 (`O_CREAT|O_EXCL`), with microsecond timestamps.
    A second run can't overwrite one, or leave an older file's looser permissions in place.
  - `download_name()` builds the FR-17 name for the file you send. It folds accents to ASCII,
    keeps only letters and digits, caps each part, and falls back to `Resume`. A listing's
    company or title can't become a path or a quote.
- **Extraction** (`app/ats/extract.py`). `pdfplumber` reads a PDF's text layer page by page, and
  `python-docx` reads a DOCX's paragraphs. A broken file is an `ExtractionError` that doesn't
  quote the file. Limits:
  - size 5 MB, and 10 pages;
  - for a DOCX, the unzipped size (20 MB, or 100x its compressed size). A small file can unzip
    to gigabytes, a *zip bomb*, and python-docx reads each part whole into memory.
- **Before Stage 12 takes uploads** (FR-18g), the extractor needs:
  - PDF parsing in a separate process, killed after ~10 s;
  - memory and CPU limits (`RLIMIT_AS` ~1 GB, `RLIMIT_CPU`), because pdfminer doesn't limit how
    far one compressed stream expands;
  - a cap on characters per page;
  - never rendering uploaded pages to images (pypdfium2's native parser).

  Tailoring only reads its own files, so 8d doesn't need these.
- **The round-trip check** (`app/tailoring/ats_check.py`) compares the text read back with the
  rendered blocks, in order.
  - Words may wrap onto new lines, and a long word (a URL over 25 characters) may break at the
    margin.
  - Headings and the name must come back as whole lines, so "Skills" inside a later sentence
    doesn't count.
  - It fails when:
    - a block is missing (`missing`), or out of order (`order`);
    - the name or email isn't in the first lines (`contact`);
    - a role's or school's dates don't come back in the file's text and parse as dates (`date`);
    - text extracts as `(cid:…)` or `�` (`garbage`);
    - a format couldn't be rendered or read back (`render`): a failed check, not a crash, and
      the other format is still kept.
  - More than 2 pages is a warning.
- **Exact wording.** For each listing skill the resume shows, the check reports whether the file
  uses the listing's own wording ("PostgreSQL" vs "Postgres"). ATS searches are often exact-phrase.
  This and the requirement flags are computed once per resume (`AtsReport`), from the PDF's text.
- **Requirement flags** come from the Stage 4 `run_checks` (years, degree, location, work
  authorization, seniority, job type).
- **No storage or endpoint yet.** Versions, the button and downloads are 8e. The eval renders and
  checks every fixture and saves the files next to its results for the manual copy-paste check.

## Revision (2026-10-14): a classic student layout
The first layout was correct but read as a draft (the user's manual check: "the text isn't bad,
it's the formatting and font"). It now follows the user's own resume, within the same ATS rules:
- a serif font (above); the name and contact line centred and bold; links shown without
  `https://` or `www.` (still clickable), and a long contact line broken between items, each
  line ending in "|", so it reads back as one line;
- a thin grey rule above each section heading (in the DOCX a border on each heading paragraph,
  since some importers drop style borders);
- the organisation (and location) in bold with its dates on the right of the same line, and the
  job title, degree or project link in italics below. If the name and dates don't fit on one
  line, the dates take their own line, so a parser never reads them inside the name. The DOCX
  uses a right tab stop at the text width;
- skills as bullets with a bold label ("**Languages:** Python, …");
- half-inch margins, 10.5 pt body;
- `tailoring.section_order` (each section once) for students who list education first.

The round trip checks the right-hand dates as their own piece, right after the name. Column
layouts, tables and icons stay out: they are what breaks parsers.

## Alternatives considered
- **ReportLab.** It's powerful, but its `Paragraph` parses an XML-like markup, so every string
  would need escaping first. That's one more place to get injection wrong.
- **HTML to PDF (WeasyPrint).** It needs system libraries (Pango), and it fetches URLs while
  rendering (the security review's SSRF concern).
- **DOCX to PDF via LibreOffice.** It would give one layout, but it needs a ~700 MB install and
  breaks "clone and run".
- **The Mac's Arial** (`/System/Library/Fonts/...`). Nothing to commit, but it's a
  machine-specific path that fails on Linux and in Docker.
- **The built-in Helvetica.** No font file, but only Western European characters render.
- **Comparing extracted text with the resume fields directly** instead of the layout blocks. That
  would duplicate the layout's decisions (how a role line or a skills line reads) in a second
  place.

## Consequences
- The PDF and the DOCX read back exactly as drawn, which a test checks for both page sizes and
  non-Latin names. The check guards future layout changes too.
- Every design change must keep passing the round trip, which is the point of having it. The
  revision did, for both formats and the 10 eval listings.
- About 1.1 MB of fonts live in the repo. They will only be updated deliberately.
- New dependencies: `fpdf2`, `python-docx`, `pdfplumber` (with `pdfminer.six`, `pypdfium2`,
  Pillow, lxml).
