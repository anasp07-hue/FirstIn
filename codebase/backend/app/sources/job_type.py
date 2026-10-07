"""Work out a job's type (full-time, part-time, internship, contract) from what the source gives us.

Sources word this differently or not at all: Lever says "Permanent", "Fixed-Term" or "Contractor",
Ashby says "FullTime" or "Intern", and Greenhouse says nothing. So, in order:

1. The title: "Intern", "Internship" or "Co-op" means an internship; "Part-time" means part-time.
   (Titles aren't used for contracts: "Contracts Manager" isn't a contract job.)
2. The source's own field, translated into our four types.
3. Otherwise None: undecided. A dashboard refresh then asks the local LLM about undecided jobs that
   match its keywords (app/ingest/job_type_llm.py, ADR 0016). Jobs still undecided count as
   full-time, because a job that mentions none of these almost always is.
"""

import re
from typing import Literal, get_args

JobType = Literal["full-time", "part-time", "internship", "contract"]
JOB_TYPES: tuple[str, ...] = get_args(JobType)

INTERN_TITLE = re.compile(r"\b(interns?|internships?|co-?ops?)\b", re.IGNORECASE)
PART_TIME_TITLE = re.compile(r"\bpart[- ]?time\b", re.IGNORECASE)

# Checked in this order, against the source's field lowercased with spaces/dashes removed, so
# "Full Time Contractor" is a contract and "PartTime" / "Part-time" both mean part-time.
SOURCE_WORDS: list[tuple[str, JobType]] = [
    ("intern", "internship"),
    ("coop", "internship"),
    ("parttime", "part-time"),
    ("contract", "contract"),
    ("temporary", "contract"),
    ("temp", "contract"),
    ("fixedterm", "contract"),
    ("freelance", "contract"),
    ("seasonal", "contract"),
    ("fulltime", "full-time"),
    ("permanent", "full-time"),
    ("regular", "full-time"),
]


def classify_job_type(title: str, source_type: str | None) -> JobType | None:
    """The job's type, or None if neither the title nor the source says."""
    if INTERN_TITLE.search(title):
        return "internship"
    if PART_TIME_TITLE.search(title):
        return "part-time"
    if source_type:
        squashed = re.sub(r"[\s_-]", "", source_type.lower())
        for word, job_type in SOURCE_WORDS:
            if word in squashed:
                return job_type
    return None
