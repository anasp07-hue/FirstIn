"""Remote OK: remoteok.com/api, a JSON feed of the newest remote jobs (Stage 9c, ADR 0028).

GET remoteok.com/api returns one array, no key and no parameters. Its terms (the first item, and
remoteok.com/legal) ask for a link back to the job's Remote OK page and the name "Remote OK" as
the source wherever the data is shown, and not to use their logo. The dashboard links to `url`
and shows "via Remote OK" (components/source-credit.tsx).

It's the newest ~100 jobs (about three months), not every open one, so it isn't a full listing:
a job missing from it hasn't closed. Its jobs close by age instead, like search-API jobs
(app/ingest/closing.py). Keywords are matched locally. Quirks:
- The first item is a legal notice, not a job (it has no `id`).
- `id` is a string; `epoch` is the posting time in Unix seconds.
- `location` is often "" and is free text ("Palo Alto", "US", "Remote").
- Some text is UTF-8 read as Latin-1 ("MÃ¼nchen" for "München"); `_repaired` undoes that.
- `salary_min`/`salary_max` are USD with 0 for "not given", and some are monthly (4000); only
  ones that look yearly are kept.
- No job type field: the title decides it.
"""

import re
from datetime import UTC, datetime

from pydantic import BaseModel

from app.config import RemoteOKConfig
from app.sources.base import Listing, RawJob, SearchQuery, SourceError, SourceSkipped, payload_id
from app.sources.http import PoliteHttp
from app.sources.job_type import classify_job_type
from app.sources.text import html_to_text

API_URL = "https://remoteok.com/api"
MIN_YEARLY_SALARY = 10_000  # below this, a salary is monthly or hourly, so it's dropped
# Signs of UTF-8 read as Latin-1/Windows-1252: "Ã" and "Â" start most accented letters; "â" plus
# "€" (Windows-1252) or a C1 control character (Latin-1) starts curly quotes and dashes.
MOJIBAKE = re.compile("[ÃÂ]|â[€\x80-\x9f]")


class _RemoteOKJob(BaseModel):
    id: str
    epoch: int
    company: str
    position: str
    description: str = ""
    location: str = ""
    salary_min: int = 0
    salary_max: int = 0
    url: str


def _repaired(text: str) -> str:
    """Text that was UTF-8 bytes read as Latin-1/Windows-1252, read again correctly. Left alone
    when it doesn't look like that or doesn't round-trip, so correct text is never damaged."""
    if not MOJIBAKE.search(text):
        return text
    for encoding in ("cp1252", "latin-1"):
        try:
            return text.encode(encoding).decode("utf-8")
        except (UnicodeEncodeError, UnicodeDecodeError):
            continue
    return text


class RemoteOKSource:
    name = "remoteok"
    board = "all"
    label = "remoteok:all"
    full_listing = False  # the newest ~100 jobs only

    def __init__(self, http: PoliteHttp, config: RemoteOKConfig) -> None:
        self.http = http
        self.config = config

    def fetch(self, query: SearchQuery) -> list[RawJob]:
        if not self.config.enabled:
            raise SourceSkipped("turned off in config.yaml (sources.remoteok.enabled)")
        body = self.http.get_json(API_URL)
        if not isinstance(body, list):
            raise SourceError(f"unexpected response shape from {self.label}")
        fetched_at = datetime.now(UTC)
        return [
            RawJob(
                source=self.name, board=self.board, company="", payload=item, fetched_at=fetched_at
            )
            for item in body
            if isinstance(item, dict) and "id" in item  # the first item is the legal notice
        ]

    def external_id(self, raw: RawJob) -> str:
        return payload_id(raw.payload)

    def normalize(self, raw: RawJob) -> Listing:
        job = _RemoteOKJob.model_validate(raw.payload)
        title = _repaired(job.position).strip()
        low, high = _yearly(job.salary_min), _yearly(job.salary_max)
        if low is not None and high is not None and high < low:
            high = None
        return Listing(
            source=self.name,
            board=self.board,
            external_id=job.id,
            url=job.url,
            title=title,
            company=_repaired(job.company).strip(),
            location=_repaired(job.location).strip() or None,
            remote=True,
            employment_type=classify_job_type(title, None),
            salary_min=low,
            salary_max=high,
            salary_currency="USD" if low is not None or high is not None else None,
            description=html_to_text(_repaired(job.description)),
            posted_at=datetime.fromtimestamp(job.epoch, UTC),
        )


def _yearly(amount: int) -> int | None:
    """A salary bound that looks yearly; None for 0 ("not given") and monthly or hourly sums."""
    return amount if amount >= MIN_YEARLY_SALARY else None
