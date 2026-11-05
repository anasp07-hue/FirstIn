"""Which company board a job URL belongs to, e.g. job-boards.greenhouse.io/stripe/jobs/1 ->
("greenhouse", "stripe") (Stage 9d, ADR 0029).

Community lists (SimplifyJobs) link to the employer's own posting. When that posting is on a
board we already fetch (data/companies.yaml), the board has the same job with its full
description, so the list's copy is skipped instead of stored as a second, text-less job. The
cross-source key (app/ingest/dedupe.py) would rarely catch it: the list writes "SF" where the
board writes "San Francisco, CA".

Only the five ATS hosts with public boards are recognised. A company page that embeds a board
(acme.com/careers?gh_jid=123) has no token in it, so it's None and the row is kept.
"""

from urllib.parse import parse_qs, urlsplit

from app.config import CompanyBoards

# Host -> source. Path segments that are part of the site, not a company token, are ignored.
HOSTS = {
    "boards.greenhouse.io": "greenhouse",
    "job-boards.greenhouse.io": "greenhouse",
    "boards.eu.greenhouse.io": "greenhouse",
    "job-boards.eu.greenhouse.io": "greenhouse",
    "jobs.lever.co": "lever",
    "jobs.eu.lever.co": "lever",
    "jobs.ashbyhq.com": "ashby",
    "jobs.smartrecruiters.com": "smartrecruiters",
    "careers.smartrecruiters.com": "smartrecruiters",
    "apply.workable.com": "workable",
}
NOT_TOKENS = {"embed", "j", "api", "v1"}


def board_ref(url: str) -> tuple[str, str] | None:
    """(source, board token in lower case) for a URL on a public ATS board, else None."""
    try:
        parts = urlsplit(url.strip())
    except ValueError:
        return None
    source = HOSTS.get((parts.hostname or "").lower())
    if source is None:
        return None
    segments = [segment for segment in parts.path.split("/") if segment]
    token = segments[0] if segments else ""
    if source == "greenhouse" and token == "embed":
        # boards.greenhouse.io/embed/job_app?for=stripe&token=123
        token = (parse_qs(parts.query).get("for") or [""])[0]
    token = token.lower()
    if not token or token in NOT_TOKENS:
        return None
    return source, token


def configured_boards(companies: CompanyBoards) -> set[tuple[str, str]]:
    """Every (source, token in lower case) in the company list, to compare with board_ref()."""
    return {
        (source, token.lower()) for source in HOSTS.values() for token in getattr(companies, source)
    }
