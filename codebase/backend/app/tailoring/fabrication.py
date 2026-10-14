"""The fabrication check: a tailored resume may not say anything its master doesn't (FR-16).

It's a *provenance* check: every claim-bearing word in a reworded piece must come from where that
piece came from. Each bullet is compared with its own source bullet (through `origin`), so
padding a bullet with a skill listed elsewhere in the resume ("CLI chatbot ... with a React UI")
is caught. The summary has no single source, so it's compared with what the resume says the
candidate did (`summary_evidence`): not the skills section, so a skill only listed there can't be
tied to work in the summary ("built X using Python").

A reworded text is flagged when it gains:
- a skill (dictionary skills by canonical name, so "JS" -> "JavaScript" is fine);
- a number (digits, money, percentages, "10k", years, "three"), or a qualifier in front of one
  ("approximately $10,000" -> "over $10,000");
- a claim word (led, managed, senior, founded ...);
- a degree, or a capitalised name in an organisation position ("at Google", "Acme Inc");
- a link or email address, including disguised ones ("evil[.]com", "evil dot com");
- the hiring company's name (the listing is the only place it could come from), and in the summary
  the posting's job title as a description of the candidate ("Data engineer with ...");
- a clause: 3 or more words in a row the source doesn't have ("..., with attention to user
  experience and visual design"). Rewording is fine; tacking on new content isn't.

It's deliberately lenient about a single new capitalised word or acronym ("UI"), and it can't see
meaning that shifts within a few words ("built" -> "designed"). The ats-resume-reviewer agent reads
sample outputs to measure what slips past it.
"""

import re
import unicodedata

from app.resume.schema import MasterResume
from app.scoring.skills import SkillMatcher
from app.tailoring.guide import TITLE_BREAK
from app.tailoring.prompting import LINK
from app.tailoring.types import TailoredContent, Violation
from app.tailoring.words import SMALL_WORDS, WORDS, stem

# A number with optional currency, thousands separators, decimals and a k/m/b suffix.
NUMBER = re.compile(r"(?<![\w.])([$€£]?)(\d[\d,]*(?:\.\d+)?)\s?([kmb]|x)?(?![a-z])", re.IGNORECASE)
NUMBER_WORDS = {
    "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9,
    "ten": 10, "eleven": 11, "twelve": 12, "dozen": 12, "dozens": 12, "hundred": 100,
    "hundreds": 100, "thousand": 1000, "thousands": 1000, "million": 1_000_000,
    "millions": 1_000_000,
}  # fmt: skip
SCALE = {"k": 1e3, "m": 1e6, "b": 1e9}  # "2x" is just 2
QUALIFIER = re.compile(
    r"\b(over|more than|at least|nearly|almost|up to|upwards of|exceeding)\s+[$€£]?\d",
    re.IGNORECASE,
)
CLAIM_WORDS = {
    "led", "lead", "leading", "managed", "manager", "mentored", "supervised", "directed",
    "director", "founded", "founder", "co-founded", "cofounded", "owned", "spearheaded",
    "headed", "senior", "staff", "principal", "chief", "head", "award", "awarded",
    "award-winning", "patent", "patented", "published", "promoted", "certified", "expert",
}  # fmt: skip
WORD = re.compile(r"[A-Za-z][\w'-]*")
DEGREE = re.compile(
    r"\b(?:Ph\.?\s?D|M\.?B\.?A|B\.?Sc?|M\.?Sc?|B\.?A|M\.?A|Bachelor'?s?|Masters?'?s?|"
    r"Doctorate|Doctoral|Associate'?s degree)\b\.?"
)
NAME = r"[A-Z][\w&.'-]*(?:\s+[A-Z][\w&.'-]*)*"
ORG_AFTER = re.compile(rf"\b(?:at|for|from|joined|by|with|alongside)\s+({NAME})")
ORG_SUFFIX = re.compile(
    rf"\b({NAME})\s+(?:Inc|LLC|Ltd|Corp|Corporation|Company|University|College|Institute|Labs)\b"
)
# Level words dropped from a posting's title to get the role ("Data Engineer Intern" -> "Data
# Engineer"). Seniority claims ("Senior") are caught as claim words anyway.
TITLE_LEVELS = {
    "intern", "internship", "co-op", "coop", "junior", "jr", "jr.", "entry", "level",
    "entry-level", "graduate", "new", "grad", "trainee", "apprentice", "i", "ii", "iii",
    "summer", "fall", "spring", "winter",
}  # fmt: skip
DOMAIN = re.compile(r"[a-z0-9-][.@][a-z]{2,}")
COMPANY_SUFFIXES = {"inc", "llc", "ltd", "corp", "corporation", "co", "company", "gmbh", "plc"}
YEAR = re.compile(r"(?:19|20)\d\d")
# Disguised dots, so "evil[.]com" and "evil dot com" are seen as links ("a dot com company" is
# prose, so not after "a", "an" or "the").
# The clause rule: this many words in a row that the source doesn't have (small words like "with"
# or "and" don't count, nor break a run) is an added clause, not a rewording: "..., with a focus on
# user interface design and functionality".
NEW_RUN = 3
DISGUISED_DOT = re.compile(
    r"\s*(?:\[\.\]|\(\.\)|\{\.\}|\[dot\]|\(dot\)"
    r"|(?<!\ba\s)(?<!\ban\s)(?<!\bthe\s)\bdot\b(?=\s*(?:com|io|net|org|dev|ai|co)\b))\s*",
    re.IGNORECASE,
)


def check_fabrication(
    content: TailoredContent,
    master: MasterResume,
    matcher: SkillMatcher,
    company: str,
    title: str,
) -> list[Violation]:
    """Everything the tailored resume says that its source doesn't. Empty means none found.

    `company` and `title` come from the listing: the company may appear only where the master
    resume already has it, and the summary may not present the candidate as the job's title.
    """
    sources = _source_texts(master)
    evidence = summary_evidence(master)
    violations: list[Violation] = []
    tailored = content.resume
    pieces = [
        *(
            (f"E{i}.{j}", text)
            for i, job in enumerate(tailored.experience, 1)
            for j, text in enumerate(job.bullets, 1)
        ),
        *(
            (f"P{i}.{j}", text)
            for i, project in enumerate(tailored.projects, 1)
            for j, text in enumerate(project.bullets, 1)
        ),
    ]
    for ref, text in pieces:
        source = content.origin[ref]
        violations += _compare(ref, source, text, sources[source], matcher, company)
    if tailored.summary and tailored.summary != master.summary:
        violations += _compare("summary", None, tailored.summary, evidence, matcher, company)
        violations += _title_claims(tailored.summary, title, master)
    return violations


def is_steering(violation: Violation, master: MasterResume, company: str) -> bool:
    """A violation only the listing can explain: a link or the hiring company's name that
    appears nowhere in the resume (skills, contact and project links included). Those mean the
    posting steered the model, so the whole reply is rejected. A link-shaped word the resume has
    elsewhere ("ASP.NET" in the skills list) is ordinary padding: that piece is reverted."""
    everything = _all_text(master)
    if violation.kind == "link":
        return violation.found not in _link_words(everything)
    if violation.kind == "company":
        return not any(_has_phrase(everything, n) for n in {company, _company_core(company)} if n)
    return False


def _all_text(master: MasterResume) -> str:
    """Every string in the resume except `application_info`."""
    data = master.model_dump(mode="json", exclude={"application_info"})
    return "\n".join(_strings(data))


def _strings(value: object) -> list[str]:
    if isinstance(value, str):
        return [value]
    if isinstance(value, dict):
        return [s for item in value.values() for s in _strings(item)]
    if isinstance(value, list):
        return [s for item in value for s in _strings(item)]
    return []


def revert(
    content: TailoredContent, master: MasterResume, violations: list[Violation]
) -> TailoredContent:
    """`content` with every flagged piece put back as the master has it (FR-16: violations are
    rejected). The model's choice and order of pieces stay; only the wording goes."""
    flagged = {v.ref for v in violations}
    if not flagged:
        return content
    sources = _source_texts(master)
    tailored = content.resume

    def fixed(prefix: str, n: int, bullets: list[str]) -> list[str]:
        return [
            sources[content.origin[f"{prefix}{n}.{j}"]] if f"{prefix}{n}.{j}" in flagged else text
            for j, text in enumerate(bullets, 1)
        ]

    resume = tailored.model_copy(
        update={
            "summary": master.summary if "summary" in flagged else tailored.summary,
            "experience": [
                job.model_copy(update={"bullets": fixed("E", i, job.bullets)})
                for i, job in enumerate(tailored.experience, 1)
            ],
            "projects": [
                project.model_copy(update={"bullets": fixed("P", i, project.bullets)})
                for i, project in enumerate(tailored.projects, 1)
            ],
        }
    )
    return content.model_copy(update={"resume": resume})


def _compare(
    ref: str,
    source_ref: str | None,
    text: str,
    source: str,
    matcher: SkillMatcher,
    company: str,
) -> list[Violation]:
    where = "your resume" if source_ref is None else f"the original ({source_ref})"
    found: list[tuple[str, str]] = []
    found += [("skill", s) for s in _new(matcher.find(text), matcher.find(source))]
    found += [("number", n) for n in _new_numbers(text, source)]
    found += [("number", q) for q in _new(_qualifiers(text), _qualifiers(source))]
    found += [("claim", w) for w in _new(_claim_words(text), _claim_words(source))]
    found += [("name", n) for n in _new_names(text, source, matcher)]
    found += [("link", w) for w in _new(_link_words(text), _link_words(source))]
    found += [("clause", run) for run in _new_runs(text, source, matcher)]
    found += [("character", ch) for ch in _new_characters(text, source)]
    if _names_company(text, company, matcher) and not _names_company(source, company, matcher):
        found.append(("company", company.strip()))
    return [
        Violation(
            ref=ref,
            source=source_ref,
            kind=kind,
            found=item[:60],
            message=f"{ref} adds {_KIND_NAMES[kind]} {item[:60]!r} that {where} doesn't have",
        )
        for kind, item in found
    ]


_KIND_NAMES = {
    "skill": "the skill",
    "number": "the number",
    "claim": "the claim",
    "name": "the name",
    "link": "the link",
    "company": "the hiring company",
    "clause": "the words",
    "character": "the character",
}


def _new(items: list[str], source_items: list[str]) -> list[str]:
    """`items` not in `source_items`, ignoring case, each once, in order."""
    have = {item.casefold() for item in source_items}
    return list(dict.fromkeys(item for item in items if item.casefold() not in have))


def _numbers(text: str) -> dict[float, str]:
    """Each number in `text` by value ("$10,000" and "10k" are both 10000) and as written."""
    values: dict[float, str] = {}
    for match in NUMBER.finditer(text):
        digits = match.group(2).rstrip(",").replace(",", "")
        try:
            value = float(digits) * SCALE.get((match.group(3) or "").lower(), 1)
        except ValueError:
            continue
        values.setdefault(value, match.group(0).strip().rstrip(","))
    for word in WORD.findall(text):
        if (value := NUMBER_WORDS.get(word.lower())) is not None:
            values.setdefault(float(value), word)
    return values


def _new_numbers(text: str, source: str) -> list[str]:
    have = _numbers(source)
    return [written for value, written in _numbers(text).items() if value not in have]


def _qualifiers(text: str) -> list[str]:
    return [match.group(1).lower() for match in QUALIFIER.finditer(text)]


def _claim_words(text: str) -> list[str]:
    return [word.lower() for word in WORD.findall(text) if word.lower() in CLAIM_WORDS]


def _new_names(text: str, source: str, matcher: SkillMatcher) -> list[str]:
    """Degrees, and capitalised names in an organisation position, that `source` doesn't have.

    A skill in that position ("migrated data from Postgres") is the skill rule's business, which
    knows the listing's name for a skill the source already shows."""
    names = [m.group(0).rstrip(".") for m in DEGREE.finditer(text)]
    names += [m.group(1) for m in ORG_AFTER.finditer(text)]
    names += [m.group(1) for m in ORG_SUFFIX.finditer(text)]
    new = [
        name
        for name in dict.fromkeys(names)
        if not _has_phrase(source, name) and not matcher.find(name)
    ]
    # "Acme" inside "Acme Inc" is the same name: report the longer one.
    return [n for n in new if not any(n != other and _has_phrase(other, n) for other in new)]


def _link_words(text: str) -> list[str]:
    """Words shaped like a link, domain or email address, with disguised dots undone first.

    Any "name.xx" or "name@xx" word counts, not just known endings ("evil.ru"). Callers compare
    with the source, so "Node.js" or "ASP.NET" where the source has them is fine."""
    plain = DISGUISED_DOT.sub(".", unicodedata.normalize("NFKC", text).replace("。", "."))
    words = (word.strip(".,;:!?()[]{}'\"").lower() for word in plain.split())
    return [word for word in words if word and (LINK.search(word) or DOMAIN.search(word))]


def _new_characters(text: str, source: str) -> list[str]:
    """Letters, marks and digits outside plain ASCII that the source doesn't have: a look-alike
    ("Lеd" with a Cyrillic "е") reads as a word the checks would catch, but isn't that word.
    Punctuation (dashes, curly quotes) is fine."""
    seen = set(source)
    return list(
        dict.fromkeys(
            ch
            for ch in text
            if not ch.isascii()
            and ch not in seen
            and unicodedata.category(ch)[0] in ("L", "M", "N")
        )
    )


def _new_runs(text: str, source: str, matcher: SkillMatcher) -> list[str]:
    """Runs of NEW_RUN or more words in a row that `source` doesn't have, as written."""
    known = {stem(word) for word in WORDS.findall(source)}
    # The listing's name for a skill the source already shows ("Postgres" for "PostgreSQL").
    for skill in set(matcher.find(text)) & set(matcher.find(source)):
        for form in matcher.skill(skill).forms_in(text):
            known |= {stem(word) for word in WORDS.findall(form)}
    runs: list[str] = []
    run: list[str] = []
    for word in [*WORDS.findall(text), ""]:  # "" ends the last run
        if word.lower() in SMALL_WORDS:
            continue
        if word and stem(word) not in known:
            run.append(word)
            continue
        if len(run) >= NEW_RUN:
            runs.append(" ".join(run))
        run = []
    return runs


def _names_company(text: str, company: str, matcher: SkillMatcher) -> bool:
    """`text` names the hiring company, in full or by its core name ("Northwind" for "Northwind
    Inc."), written as the company writes it ("Ramp", not "ramp up"). A company named after a
    skill ("MongoDB") is left to the skill rule."""
    names = {" ".join(company.split()), _company_core(company)} - {""}
    return any(
        not matcher.find(name) and re.search(rf"(?<!\w){re.escape(name)}(?!\w)", text)
        for name in names
    )


def _company_core(company: str) -> str:
    words = re.sub(r"[.,]", " ", company).split()
    while words and words[-1].lower() in COMPANY_SUFFIXES:
        words.pop()
    return " ".join(words)


def _has_phrase(text: str, phrase: str) -> bool:
    phrase = " ".join(phrase.split())
    if not phrase:
        return False
    return re.search(rf"(?<!\w){re.escape(phrase)}(?!\w)", text, re.IGNORECASE) is not None


def _source_texts(master: MasterResume) -> dict[str, str]:
    texts = {}
    for i, job in enumerate(master.experience, 1):
        for j, bullet in enumerate(job.bullets, 1):
            texts[f"E{i}.{j}"] = bullet
    for i, project in enumerate(master.projects, 1):
        for j, bullet in enumerate(project.bullets, 1):
            texts[f"P{i}.{j}"] = bullet
    return texts


def _title_claims(summary: str, title: str, master: MasterResume) -> list[Violation]:
    """The summary presenting the candidate as the posting's job ("Data engineer with ...", "As a
    data engineer, ..."), unless they've held that title. Seeking it ("looking for a data
    engineering internship") is fine, so only a sentence that starts with the title counts."""
    core = _title_core(title)
    if not core or any(_has_phrase(job.title, core) for job in master.experience):
        return []
    starts = re.compile(rf"^(?:as\s+)?(?:an?\s+)?{re.escape(core)}(?!\w)", re.IGNORECASE)
    sentences = (part.strip() for part in re.split(r"[.!?;]", summary))
    if not any(starts.match(sentence) for sentence in sentences):
        return []
    return [
        Violation(
            ref="summary",
            source=None,
            kind="title",
            found=core[:60],
            message=f"summary presents you as a {core[:60]!r}, a title your resume doesn't have",
        )
    ]


def _title_core(title: str) -> str:
    """The role in a job title: "Software Engineer Intern, Backend" -> "Software Engineer"."""
    first = TITLE_BREAK.split(title, maxsplit=1)[0]
    words = [w for w in first.split() if w.lower() not in TITLE_LEVELS and not YEAR.fullmatch(w)]
    return " ".join(words)


def summary_evidence(master: MasterResume) -> str:
    """What a rewritten summary may draw on: what the resume says the candidate did and studied.

    The old summary, every role (title, company, bullets) and project (name, bullets), education
    and certifications. Not the skills section: a skill only listed there is something the
    candidate knows, and naming it in a summary sentence ties it to work ("built X using Python")
    that no bullet shows. The skills section is on the same page anyway. Not contact details
    either, whose digits would count as numbers the summary may use.
    """
    parts = [master.summary or ""]
    for job in master.experience:
        parts += [job.title, job.company, job.location or "", job.dates.raw, *job.bullets]
    for project in master.projects:
        parts += [project.name, *project.bullets]
    for school in master.education:
        parts += [school.school, school.degree, school.dates.raw, *school.details]
    parts += master.certifications
    return "\n".join(part for part in parts if part)
