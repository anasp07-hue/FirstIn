"""Hard-requirement checks: years, degree, location/remote, work authorization, seniority, job type.

Each check compares what the listing asks for with what the master resume says and returns a
`Check` with a 0-1 fit. When the listing doesn't ask, or the resume doesn't say, the check is
"n/a" or "unknown" and carries no fit, so a missing fact is neutral instead of a penalty.
"""

import re
from dataclasses import dataclass, field
from datetime import date

from app.ingest.filters import contains_phrase
from app.models import Job
from app.resume.schema import ApplicationInfo, MasterResume
from app.scoring.sections import NICE_LINE
from app.scoring.types import Check
from app.sources.text import mentions_remote

MAX_YEARS = 15  # "20 years in business" style noise


def _round(fit: float) -> float:
    return round(fit, 2)


MAX_TEXT_CHARS = 100_000  # a real listing is a few thousand; this bounds regex work on junk
MAX_SENTENCE_CHARS = 1_000


def _sentences(text: str) -> list[str]:
    parts = re.split(r"[;\n]|(?<=[a-z\)])\.\s", text[:MAX_TEXT_CHARS])
    return [part.strip()[:MAX_SENTENCE_CHARS] for part in parts if part.strip()]


# --- the candidate, derived from the resume --------------------------------------------------

DEGREE_NAMES = {0: "no degree", 1: "associate", 2: "bachelor's", 3: "master's", 4: "doctorate"}


@dataclass
class Candidate:
    years: float
    degree_done: int  # highest finished degree level (0 = none, or no education listed)
    degree_pending: int  # highest degree still in progress
    has_education: bool
    info: ApplicationInfo | None
    is_student: bool
    preferred_locations: list[str] = field(default_factory=list)
    job_types: list[str] = field(default_factory=list)  # types you're looking for; empty = any


def years_of_experience(resume: MasterResume, today: date) -> float:
    """Total time in the experience list, with overlapping jobs counted once."""
    spans = sorted(
        (job.dates.start, min(job.dates.end or today, today))
        for job in resume.experience
        if job.dates.start <= today
    )
    months = 0
    current: tuple[date, date] | None = None
    for start, end in spans:
        if current and start <= current[1]:
            current = (current[0], max(current[1], end))
            continue
        if current:
            months += _months(*current)
        current = (start, end)
    if current:
        months += _months(*current)
    return months / 12


def _months(start: date, end: date) -> int:
    return max(0, (end.year - start.year) * 12 + (end.month - start.month) + 1)


# Resume degree names are short ("B.S. Computer Science"), so abbreviations can be matched freely.
RESUME_DEGREE = [
    (4, re.compile(r"ph\.?d|doctor", re.IGNORECASE)),
    (3, re.compile(r"(?i:master)|\bM\.?S\.?c?\b|\bM\.?A\b|\bM\.?Eng\b|\bMBA\b|\bM\.?Tech\b")),
    (2, re.compile(r"(?i:bachelor)|\bB\.?S\.?c?\b|\bB\.?A\b|\bB\.?Eng\b|\bB\.?Tech\b|\bB\.?E\b")),
    (1, re.compile(r"associate|\bA\.?A\.?S?\b", re.IGNORECASE)),
]


def degree_level_of(degree: str) -> int:
    for level, pattern in RESUME_DEGREE:
        if pattern.search(degree):
            return level
    return 0


def build_candidate(
    resume: MasterResume,
    search_locations: list[str],
    today: date,
    job_types: list[str] | None = None,
) -> Candidate:
    done = pending = 0
    for entry in resume.education:
        level = degree_level_of(entry.degree)
        if entry.dates.end is None or entry.dates.end > today:
            pending = max(pending, level)
        else:
            done = max(done, level)
    info = resume.application_info
    places = [*(info.preferred_locations if info else []), *search_locations]
    return Candidate(
        years=years_of_experience(resume, today),
        degree_done=done,
        degree_pending=pending,
        has_education=bool(resume.education),
        info=info,
        is_student=pending > 0,
        preferred_locations=list(dict.fromkeys(places)),
        job_types=list(job_types or []),
    )


# --- years -----------------------------------------------------------------------------------

YEARS = re.compile(
    r"(\d{1,2})(?:\s*(?:-|–|to)\s*\d{1,2})?\s*(?:\+\s*)?(?:years?|yrs?)\b", re.IGNORECASE
)
EXPERIENCE_WORDS = re.compile(
    r"experience|professional|hands[- ]on|working|industry", re.IGNORECASE
)


def required_years(description: str) -> int | None:
    found = [
        int(match.group(1))
        for sentence in _sentences(description)
        if EXPERIENCE_WORDS.search(sentence) and not NICE_LINE.search(sentence)
        for match in YEARS.finditer(sentence)
    ]
    found = [years for years in found if years <= MAX_YEARS]
    return max(found) if found else None


def check_years(job: Job, candidate: Candidate) -> Check:
    needed = required_years(job.description)
    if not needed:
        return Check(name="years", status="n/a", fit=None, detail="no experience requirement found")
    fit = _round(min(1.0, candidate.years / needed))
    have = f"you have {candidate.years:.1f}"
    if fit >= 1:
        return Check(name="years", status="pass", fit=1.0, detail=f"asks {needed}+ years; {have}")
    status = "partial" if fit >= 0.5 else "fail"
    return Check(name="years", status=status, fit=fit, detail=f"asks {needed}+ years; {have}")


# --- degree ----------------------------------------------------------------------------------

JOB_DEGREE = [
    (4, re.compile(r"ph\.?d|doctorate|doctoral", re.IGNORECASE)),
    (
        3,
        re.compile(
            r"(?i:master['’]s\b|masters\b|master\s+(?:of|degree)\b|"
            r"graduate degree|advanced degree)|"
            r"\b(?:M\.S\.?|MSc|MEng|MBA)(?=\s+(?:in|degree|or|and)\b|[,/)])|"
            r"\b(?:MS|MA)(?=\s+(?:in|degree)\b|/(?:BS|BA|MS|MA)\b|\s+(?:or|and)\s+(?:BS|BA|MS|MA|PhD|master|bachelor)\b)"
        ),
    ),
    (
        2,
        re.compile(
            r"(?i:bachelor['’]?s?\b|undergraduate degree|college degree|university degree|"
            r"four[- ]year degree|4[- ]year degree)|"
            r"\b(?:B\.S\.?|B\.A\.?|BSc|BEng)(?=\s+(?:in|degree|or|and)\b|[,/)])|"
            r"\b(?:BS|BA)(?=\s+(?:in|degree)\b|/(?:BS|BA|MS|MA)\b|\s+(?:or|and)\s+(?:BS|BA|MS|MA|PhD|master|bachelor)\b)"
        ),
    ),
    (1, re.compile(r"associate['’]?s?\s+degree", re.IGNORECASE)),
]
EQUIVALENT = re.compile(
    r"or equivalent|equivalent (?:practical |work )?experience|in lieu of|or related experience|"
    r"or comparable|or relevant experience",
    re.IGNORECASE,
)
ENROLLED = re.compile(
    r"pursuing|currently enrolled|current student|enrolled in|rising", re.IGNORECASE
)


def _levels_in(sentence: str) -> list[int]:
    return [level for level, pattern in JOB_DEGREE if pattern.search(sentence)]


def required_degree(description: str) -> tuple[int, bool, bool] | None:
    """(level, soft, student-friendly) of the degree the listing requires, or None.

    `soft` = "or equivalent experience". With "bachelor's or master's" the lower one is the
    requirement. Sentences that say "preferred" or "a plus" aren't requirements.
    """
    best: tuple[int, bool, bool] | None = None
    for sentence in _sentences(description):
        levels = _levels_in(sentence)
        if not levels or NICE_LINE.search(sentence):
            continue
        level = min(levels)
        if best is None or level > best[0]:
            best = (level, bool(EQUIVALENT.search(sentence)), bool(ENROLLED.search(sentence)))
    return best


def check_degree(job: Job, candidate: Candidate) -> Check:
    required = required_degree(job.description)
    if required is None:
        return Check(name="degree", status="n/a", fit=None, detail="no degree requirement found")
    level, soft, pursuing_ok = required
    asks = DEGREE_NAMES[level]
    if not candidate.has_education:
        return Check(
            name="degree", status="unknown", fit=None, detail=f"asks {asks}; no education listed"
        )
    if candidate.degree_done >= level:
        return Check(name="degree", status="pass", fit=1.0, detail=f"asks {asks}; you meet it")
    if candidate.degree_pending >= level:
        fit = 1.0 if pursuing_ok else 0.7
        status = "pass" if pursuing_ok else "partial"
        return Check(name="degree", status=status, fit=fit, detail=f"asks {asks}; in progress")
    if soft or candidate.degree_done == level - 1:
        fit = 0.7 if soft else 0.4
        why = "or equivalent experience" if soft else "one level below"
        return Check(name="degree", status="partial", fit=fit, detail=f"asks {asks}; {why}")
    return Check(
        name="degree",
        status="fail",
        fit=0.0,
        detail=f"asks {asks}; highest you list is {DEGREE_NAMES[candidate.degree_done]}",
    )


# --- location / remote -----------------------------------------------------------------------


def check_location(job: Job, candidate: Candidate) -> Check:
    info = candidate.info
    remote = job.remote is True or (job.remote is None and mentions_remote(job.location))
    if remote and not (info and info.open_to_remote is False):
        return Check(name="location", status="pass", fit=1.0, detail="remote")
    if not job.location:
        return Check(name="location", status="unknown", fit=None, detail="no location listed")
    if not candidate.preferred_locations:
        return Check(
            name="location",
            status="unknown",
            fit=None,
            detail=f"{job.location}; you haven't listed preferred locations",
        )
    if any(contains_phrase(job.location, place) for place in candidate.preferred_locations):
        return Check(name="location", status="pass", fit=1.0, detail=f"{job.location}: preferred")
    if info and info.willing_to_relocate is True:
        return Check(
            name="location", status="partial", fit=0.6, detail=f"{job.location}: you'd relocate"
        )
    if info and info.willing_to_relocate is False:
        return Check(
            name="location",
            status="fail",
            fit=0.1,
            detail=f"{job.location}: outside your locations, no relocation",
        )
    return Check(
        name="location",
        status="partial",
        fit=0.3,
        detail=f"{job.location}: outside your preferred locations",
    )


# --- work authorization ----------------------------------------------------------------------

NO_SPONSOR = re.compile(
    r"(?:will|does|do|can|could|would)\s*(?:not|n't)\s+(?:\w+\s+){0,3}sponsor|"
    r"(?:unable|not able|not in a position|cannot|can't|won't|not eligible)\s+"
    r"(?:\w+\s+){0,3}sponsor|"
    r"\bno\s+(?:visa\s+)?sponsorship|sponsorship\s+(?:is\s+)?(?:not|unavailable)|"
    r"without\s+(?:the need for\s+)?(?:visa\s+)?sponsorship|"
    r"not\s+offer(?:ing)?\s+(?:visa\s+)?sponsorship",
    re.IGNORECASE,
)
MUST_BE_AUTHORIZED = re.compile(
    r"must be (?:legally )?(?:authorized|eligible) to work|"
    r"(?:legally )?authorized to work in the|work authorization",
    re.IGNORECASE,
)
CITIZEN_ONLY = re.compile(
    r"(?<![\w-])u\.?s\.?\s+citizen|citizenship (?:is )?required|must be a (?:u\.?s\.? )?citizen|"
    r"\bus persons?\b|\bITAR\b",
    re.IGNORECASE,
)
# Wording that opens the role to non-citizens, so a nearby "U.S. citizen" isn't a restriction.
CITIZEN_OPEN = re.compile(
    r"non-?\s?u\.?s\.?\s+citizen|permanent residents?|green card|open to|welcome|regardless of",
    re.IGNORECASE,
)
CLEARANCE = re.compile(
    r"security clearance|secret clearance|top secret|ts/sci|clearance required", re.IGNORECASE
)


def _needs_sponsorship(info: ApplicationInfo | None, job: Job) -> bool | None:
    if info is None:
        return None
    if info.needs_sponsorship is not None:
        return info.needs_sponsorship
    # Authorized in a country the job is in, and nothing says otherwise: no sponsorship needed.
    if any(contains_phrase(job.location or "", country) for country in info.authorized_countries):
        return False
    return None


def check_work_authorization(job: Job, candidate: Candidate) -> Check:
    text, info = job.description, candidate.info
    parts: list[tuple[str, float | None]] = []  # (what was found, fit or None = unknown)
    needs = _needs_sponsorship(info, job)
    if NO_SPONSOR.search(text):
        fit = None if needs is None else (0.0 if needs else 1.0)
        parts.append(("no sponsorship offered", fit))
    elif MUST_BE_AUTHORIZED.search(text):
        fit = None if needs is None else (0.5 if needs else 1.0)
        parts.append(("must be authorized to work", fit))
    if any(
        CITIZEN_ONLY.search(sentence) and not CITIZEN_OPEN.search(sentence)
        for sentence in _sentences(text)
    ):
        auth = (info.work_authorization or "").lower() if info else ""
        fit = None if not auth else (1.0 if "citizen" in auth and "non" not in auth else 0.0)
        parts.append(("citizenship required", fit))
    if CLEARANCE.search(text):
        parts.append(("security clearance required", 0.3))
    if not parts:
        return Check(name="work authorization", status="n/a", fit=None, detail="nothing asked")
    known = [fit for _, fit in parts if fit is not None]
    found = "; ".join(label for label, _ in parts)
    if not known:
        return Check(
            name="work authorization",
            status="unknown",
            fit=None,
            detail=f"{found}; add application_info to your resume to check",
        )
    fit = min(known)
    status = "pass" if fit >= 1 else "fail" if fit <= 0.1 else "partial"
    return Check(name="work authorization", status=status, fit=_round(fit), detail=found)


# --- seniority -------------------------------------------------------------------------------

LEVELS = {0: "intern", 1: "entry-level", 2: "mid-level", 3: "senior", 4: "lead or above"}
# Checked in order, and the first match wins. Intern and junior markers come first so that
# "Solutions Architect Intern" is an internship, not a lead role.
TITLE_LEVEL = [
    (0, re.compile(r"\b(?:intern|internship|co-?op)\b", re.IGNORECASE)),
    (
        1,
        re.compile(
            r"\b(?:junior|jr\.?|entry[- ]level|new grad(?:uate)?|graduate|apprentice|associate)\b",
            re.IGNORECASE,
        ),
    ),
    (
        4,
        re.compile(
            r"\b(?:staff|principal|lead|manager|director|head of|vp|vice president|architect|"
            r"distinguished)\b",
            re.IGNORECASE,
        ),
    ),
    (3, re.compile(r"\b(?:senior|sr\.?|iii|level 3)\b", re.IGNORECASE)),
    (2, re.compile(r"\b(?:ii|level 2|mid[- ]level)\b", re.IGNORECASE)),
]
ENTRY_IN_BODY = re.compile(
    r"entry[- ]level|new grad(?:uate)?s?|recent graduates?|early[- ]career", re.IGNORECASE
)


def job_level(job: Job) -> int | None:
    for level, pattern in TITLE_LEVEL:
        if pattern.search(job.title):
            return level
    if job.employment_type == "internship":
        return 0
    if re.search(r"\b(?:engineer|developer|analyst|scientist)\s+(?:I|1)\b", job.title, re.I):
        return 1
    if ENTRY_IN_BODY.search(job.description[:1500]):
        return 1
    return None


def candidate_levels(candidate: Candidate) -> set[int]:
    if candidate.years < 2:
        return {0, 1} if candidate.is_student else {1}
    if candidate.years < 5:
        return {2}
    if candidate.years < 8:
        return {3}
    return {4}


def check_seniority(job: Job, candidate: Candidate) -> Check:
    wanted = job_level(job)
    if wanted is None:
        return Check(name="seniority", status="unknown", fit=None, detail="level not stated")
    mine = candidate_levels(candidate)
    if wanted in mine:
        fit = 1.0
    else:
        gap = min(abs(wanted - level) for level in mine)
        above = wanted > max(mine)  # the job is more senior than you
        fit = (0.5 if gap == 1 else 0.0) if above else (0.7 if gap == 1 else 0.4)
    status = "pass" if fit >= 1 else "fail" if fit <= 0.1 else "partial"
    detail = f"{LEVELS[wanted]} role; your {candidate.years:.1f} years suit {_names(mine)}"
    return Check(name="seniority", status=status, fit=fit, detail=detail)


def _names(levels: set[int]) -> str:
    return " or ".join(LEVELS[level] for level in sorted(levels))


# --- job type --------------------------------------------------------------------------------


def check_job_type(job: Job, candidate: Candidate) -> Check:
    """Is this the kind of job (internship, full-time, ...) the search is for?

    Without `search.job_types` there is no preference, so the check doesn't apply. A job whose
    type can't be told counts as full-time, the same assumption the search filter makes.
    """
    if not candidate.job_types:
        return Check(name="job type", status="n/a", fit=None, detail="no job type preference set")
    kind = job.employment_type or "full-time"
    stated = "" if job.employment_type else " (assumed: not stated)"
    wanted = ", ".join(candidate.job_types)
    if kind in candidate.job_types:
        return Check(name="job type", status="pass", fit=1.0, detail=f"{kind}{stated}: wanted")
    return Check(
        name="job type", status="fail", fit=0.0, detail=f"{kind}{stated}; you want {wanted}"
    )


# --- all together ----------------------------------------------------------------------------


def run_checks(job: Job, candidate: Candidate) -> list[Check]:
    return [
        check_years(job, candidate),
        check_degree(job, candidate),
        check_location(job, candidate),
        check_work_authorization(job, candidate),
        check_seniority(job, candidate),
        check_job_type(job, candidate),
    ]


def requirements_fit(checks: list[Check]) -> float | None:
    """Blend of the average fit and the worst fit, so one clear miss (say, no sponsorship) pulls
    the score down instead of hiding among passes. None when no check could be judged."""
    fits = [check.fit for check in checks if check.fit is not None]
    if not fits:
        return None
    return sum(fits) / len(fits) * 0.5 + min(fits) * 0.5
