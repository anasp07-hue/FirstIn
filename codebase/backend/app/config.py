"""App settings from `config.yaml` at the repo root.

Config says *how the app runs* (where files live, which companies to watch, search defaults).
Data (the resume, jobs) is what the app works on. Keeping them apart means anyone can point the
app at their own files without touching code.
"""

import re
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator

from app.sources.job_type import JobType
from app.sources.smartrecruiters import DEFAULT_MAX_DETAILS

# app/config.py -> app -> backend -> codebase -> repo root
REPO_ROOT = Path(__file__).resolve().parents[3]
CONFIG_FILE = "config.yaml"
BOARD_TOKEN = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")


class SearchDefaults(BaseModel):
    """Filters applied to every search (FR-5). Dashboards will be able to override them later."""

    model_config = ConfigDict(extra="forbid")

    # A job passes if any of these appears in its location as whole words (case-insensitive),
    # so "US" matches "Seattle, WA, US" but not "Austin". Empty = anywhere.
    locations: list[str] = []
    # include: location match OR remote · only: remote jobs only · exclude: no remote jobs
    remote: Literal["include", "only", "exclude"] = "include"
    # Drop jobs posted longer ago than this. Jobs with no known date are kept. null = no limit.
    max_age_days: int | None = Field(default=30, ge=1)
    # Drop jobs whose title contains any of these words.
    exclude_keywords: list[str] = []
    # Keep only these job types. Empty = all. Jobs whose type can't be told count as full-time.
    job_types: list[JobType] = []


class CompanyBoards(BaseModel):
    """Company job boards per ATS, as `board token: display name`.

    The token is the company's id in the board URL (e.g. `stripe` in
    boards.greenhouse.io/stripe). The display name is how it's shown ("OpenAI", not "Openai").
    """

    model_config = ConfigDict(extra="forbid")

    greenhouse: dict[str, str] = {}
    lever: dict[str, str] = {}
    ashby: dict[str, str] = {}
    smartrecruiters: dict[str, str] = {}
    workable: dict[str, str] = {}

    @field_validator("greenhouse", "lever", "ashby", "smartrecruiters", "workable")
    @classmethod
    def _tokens_are_plain_names(cls, boards: dict[str, str]) -> dict[str, str]:
        # Tokens go into the API URL path, so "../x" or "a?b" would quietly hit the wrong page.
        for token in boards:
            if not BOARD_TOKEN.fullmatch(token):
                raise ValueError(
                    f'board token "{token}" should be the plain name from the careers URL '
                    f"(letters, digits, '.', '_', '-'), e.g. stripe"
                )
        return boards

    def merged_with(self, other: "CompanyBoards") -> "CompanyBoards":
        """Both lists combined; `other` wins when the same token is in both."""
        return CompanyBoards(
            greenhouse=self.greenhouse | other.greenhouse,
            lever=self.lever | other.lever,
            ashby=self.ashby | other.ashby,
            smartrecruiters=self.smartrecruiters | other.smartrecruiters,
            workable=self.workable | other.workable,
        )

    def count(self) -> int:
        return sum(len(boards) for boards in self.model_dump().values())


def _check_keyword_groups(groups: list[list[str]]) -> list[list[str]]:
    for index, group in enumerate(groups):
        if len(group) < 2 or not all(term.strip() for term in group):
            raise ValueError(f"group {index} should list at least two non-blank terms, got {group}")
    return groups


class KeywordGroups(BaseModel):
    """Groups of job-title terms that mean the same thing, e.g. software engineer / developer.

    Searching for any term in a group also searches the rest of its group (query expansion).
    """

    model_config = ConfigDict(extra="forbid")

    groups: list[list[str]] = []

    _check = field_validator("groups")(_check_keyword_groups)


class ScoreWeights(BaseModel):
    """How much each component counts toward the 0-100 match score (spec FR-10).

    Only the ratios matter: a component that couldn't be computed (no embeddings yet, a job
    with no stated requirements) is left out and the others are rescaled to fill its share.
    """

    model_config = ConfigDict(extra="forbid")

    semantic: float = Field(default=0.2, ge=0)
    keyword: float = Field(default=0.2, ge=0)
    requirements: float = Field(default=0.6, ge=0)


class PriorityThresholds(BaseModel):
    """Lowest total score for each priority (FR-13a). Below `medium` is Low."""

    model_config = ConfigDict(extra="forbid")

    high: int = Field(default=65, ge=1, le=100)
    medium: int = Field(default=55, ge=0, le=99)

    @model_validator(mode="after")
    def _high_above_medium(self) -> "PriorityThresholds":
        if self.high <= self.medium:
            raise ValueError(f"high ({self.high}) must be above medium ({self.medium})")
        return self


class EvidenceConfig(BaseModel):
    """When a listing says too little to be rated High (a search API's snippet, a one-liner).

    Below either limit the score is capped one point under the High threshold: at most Medium.
    """

    model_config = ConfigDict(extra="forbid")

    min_skills: int = Field(default=3, ge=0)  # known skills the listing names (not its company)
    min_chars: int = Field(default=1000, ge=0)  # length of the description text


class ScoringConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    weights: ScoreWeights = ScoreWeights()
    priority_thresholds: PriorityThresholds = PriorityThresholds()
    evidence: EvidenceConfig = EvidenceConfig()
    # Within keyword coverage: how much required skills count versus nice-to-have ones.
    required_skill_share: float = Field(default=0.75, ge=0, le=1)
    # Shared starter skills dictionary, committed to the repo. Your own extras go in `extra_skills`.
    skills_file: Path = Path("data/skills.yaml")
    # Extra skills, added to the dictionary. Format: `Name: [alias, alias]`.
    extra_skills: dict[str, list[str]] = {}
    # The embedding model is EMBED_MODEL in .env (app/settings.py), next to the other model names.
    # Cosine similarity is rescaled to 0-1: at or below `floor` scores 0, at or above `ceiling` 1.
    # nomic-embed-text rarely goes below ~0.4 or above ~0.8 for resume-vs-job text; 4c tunes these.
    similarity_floor: float = Field(default=0.40, ge=0, lt=1)
    similarity_ceiling: float = Field(default=0.80, gt=0, le=1)

    @model_validator(mode="before")
    @classmethod
    def _embed_model_moved(cls, data: Any) -> Any:
        if isinstance(data, dict) and "embed_model" in data:
            raise ValueError(
                "embed_model moved to EMBED_MODEL in .env (Stage 7); delete it from config.yaml"
            )
        return data

    @model_validator(mode="after")
    def _ceiling_above_floor(self) -> "ScoringConfig":
        if self.similarity_ceiling <= self.similarity_floor:
            raise ValueError("similarity_ceiling must be above similarity_floor")
        return self

    @model_validator(mode="after")
    def _some_weight(self) -> "ScoringConfig":
        w = self.weights
        if w.semantic + w.keyword + w.requirements <= 0:
            raise ValueError("weights: at least one weight must be above 0")
        return self


SectionName = Literal["summary", "education", "experience", "projects", "skills", "certifications"]
SECTION_ORDER: tuple[SectionName, ...] = (
    "summary", "experience", "projects", "education", "skills", "certifications"
)  # fmt: skip


class TailoringConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # Paper size of tailored resumes (Stage 8d): US Letter, or A4 everywhere else.
    page_size: Literal["letter", "a4"] = "letter"
    # Longest a tailored resume may run; past it, the lines least relevant to the job go first.
    max_pages: int = Field(default=1, ge=1, le=2)
    # The resume's sections, top to bottom; each one once. Students often put education first.
    section_order: list[SectionName] = Field(default_factory=lambda: list(SECTION_ORDER))

    @field_validator("section_order")
    @classmethod
    def _every_section_once(cls, order: list[SectionName]) -> list[SectionName]:
        if sorted(order) != sorted(SECTION_ORDER):
            raise ValueError(f"list each of {', '.join(SECTION_ORDER)} exactly once")
        return order


# The Muse's level names, spelled as its API wants them.
MuseLevel = Literal["Entry Level", "Mid Level", "Senior Level", "management", "Internship"]


class AdzunaConfig(BaseModel):
    """Adzuna's job search API (keys ADZUNA_APP_ID / ADZUNA_APP_KEY in .env). The free key allows
    25 calls a minute and 250 a day; each keyword and page is one call."""

    model_config = ConfigDict(extra="forbid")

    enabled: bool = True
    # Which country's jobs to search: two letters, as in Adzuna's URLs (us, gb, ca, de, ...).
    country: str = Field(default="us", pattern=r"^[a-z]{2}$")
    # Calls per UTC day, kept under Adzuna's 250 to leave a margin. null = no limit; 0 = off.
    daily_calls: int | None = Field(default=200, ge=0)
    # One query per keyword (your own keywords first, then synonyms and similar titles).
    max_keywords: int = Field(default=10, ge=1, le=50)
    max_pages: int = Field(default=2, ge=1, le=20)  # per keyword; 50 jobs a page, newest first


class JoobleConfig(BaseModel):
    """Jooble's job search API (key JOOBLE_API_KEY in .env). Its free key allows 500 calls in its
    whole lifetime, so the defaults are small: about 3 months of daily refreshes."""

    model_config = ConfigDict(extra="forbid")

    enabled: bool = True
    location: str = Field(default="", max_length=100)  # a city, region or country; blank = any
    # The country your key covers (a key from jooble.org covers the US). Added to each job's
    # location, which Jooble gives without it ("Redmond, WA"), so a "US" location filter matches.
    # Blank = add nothing.
    country: str = Field(default="US", max_length=50)
    daily_calls: int | None = Field(default=5, ge=0)  # null = no daily limit; 0 = off
    total_calls: int | None = Field(default=450, ge=0)  # calls ever; under the key's 500
    max_keywords: int = Field(default=3, ge=1, le=50)
    max_pages: int = Field(default=1, ge=1, le=20)


class MuseConfig(BaseModel):
    """The Muse's public jobs API (no key needed; MUSE_API_KEY in .env raises its rate limit).
    It can't search by keyword: it lists jobs by category, level and location, and the keywords
    are matched locally. It runs only once `categories` or `levels` are set."""

    model_config = ConfigDict(extra="forbid")

    enabled: bool = True
    # E.g. ["Software Engineering", "Data Science"]; see themuse.com/developers/api/v2.
    categories: list[str] = []
    levels: list[MuseLevel] = []
    locations: list[str] = []  # e.g. ["New York, NY", "Flexible / Remote"]; empty = anywhere
    # 20 jobs a page, at 1 request/s. Its order isn't by date, so every page up to this is read.
    max_pages: int = Field(default=50, ge=1, le=500)


class HimalayasConfig(BaseModel):
    """Himalayas' remote-job search (no key needed; HIMALAYAS_API_KEY in .env gives you your
    own allowance). Each keyword is one search, 20 jobs a page."""

    model_config = ConfigDict(extra="forbid")

    enabled: bool = True
    max_keywords: int = Field(default=5, ge=1, le=50)
    max_pages: int = Field(default=3, ge=1, le=50)  # per keyword


class RemoteOKConfig(BaseModel):
    """Remote OK's feed of the newest remote jobs (no key; one request per refresh)."""

    model_config = ConfigDict(extra="forbid")

    enabled: bool = True


class HackerNewsConfig(BaseModel):
    """Hacker News' monthly "Ask HN: Who is hiring?" thread, through Algolia's HN API (no key;
    two requests per refresh)."""

    model_config = ConfigDict(extra="forbid")

    enabled: bool = True


class SimplifyList(BaseModel):
    """One SimplifyJobs list: a GitHub repo whose listings.json has every job it ever listed."""

    model_config = ConfigDict(extra="forbid")

    repo: str = Field(pattern=r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")  # owner/name on GitHub
    branch: str = Field(default="dev", pattern=r"^[A-Za-z0-9_.-]+$")
    # What kind of jobs the list has. It's fetched only when search.job_types includes it (or
    # is empty), so an internship search doesn't download the new-grad list.
    job_type: JobType


def _default_simplify_lists() -> dict[str, SimplifyList]:
    return {
        "internships": SimplifyList(
            repo="SimplifyJobs/Summer2027-Internships", job_type="internship"
        ),
        "new-grad": SimplifyList(repo="SimplifyJobs/New-Grad-Positions", job_type="full-time"),
    }


class SimplifyConfig(BaseModel):
    """The SimplifyJobs internship and new-grad lists on GitHub (no key; one ~13 MB download per
    list and refresh, reused from the session cache within board_reuse_minutes)."""

    model_config = ConfigDict(extra="forbid")

    enabled: bool = True
    # Name -> list. The name is the board in the database, so keep it when a repo is renamed
    # (they're renamed each year, e.g. Summer2026-Internships -> Summer2027-Internships).
    lists: dict[str, SimplifyList] = Field(default_factory=_default_simplify_lists)

    @field_validator("lists")
    @classmethod
    def _names_are_plain(cls, lists: dict[str, SimplifyList]) -> dict[str, SimplifyList]:
        for name in lists:
            if not BOARD_TOKEN.fullmatch(name):
                raise ValueError(f'list name "{name}" should be letters, digits, ".", "_" or "-"')
        return lists


class SourcesConfig(BaseModel):
    """How the job sources behave (Stage 9). Which companies to watch is `companies`."""

    model_config = ConfigDict(extra="forbid")

    # SmartRecruiters needs one request per job for its description (1 per second), so at most
    # this many matching jobs per company are fetched in full each refresh (ADR 0025).
    smartrecruiters_max_details: int = Field(default=DEFAULT_MAX_DETAILS, ge=1, le=1000)
    # Search APIs ask for jobs posted since their last complete search, minus this many days,
    # for listings they indexed late (FR-8b).
    search_overlap_days: int = Field(default=2, ge=0, le=30)
    # A company board fetched less than this many minutes ago is read from the session cache
    # (data/cache) instead of fetched again (FR-8b, FR-29). 0 = no cache: always fetch.
    board_reuse_minutes: int = Field(default=60, ge=0, le=1440)
    adzuna: AdzunaConfig = AdzunaConfig()
    jooble: JoobleConfig = JoobleConfig()
    muse: MuseConfig = MuseConfig()
    himalayas: HimalayasConfig = HimalayasConfig()
    remoteok: RemoteOKConfig = RemoteOKConfig()
    simplify: SimplifyConfig = SimplifyConfig()
    hn: HackerNewsConfig = HackerNewsConfig()


class AppConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    resume_path: Path = Path("data/private/master_resume.yaml")
    # The SQLite database with your jobs and dashboards. Created on first use.
    database_path: Path = Path("data/private/auto_job.db")
    # Shared starter list of company boards, committed to the repo. null = don't use it.
    companies_file: Path | None = Path("data/companies.yaml")
    # Your own extra companies, added on top of companies_file.
    companies: CompanyBoards = CompanyBoards()
    search: SearchDefaults = SearchDefaults()
    sources: SourcesConfig = SourcesConfig()
    # Shared starter list of related job-title terms, committed to the repo. null = don't use it.
    keyword_groups_file: Path | None = Path("data/keyword_groups.yaml")
    # Your own extra groups, added to keyword_groups_file's.
    keyword_groups: list[list[str]] = []
    scoring: ScoringConfig = ScoringConfig()
    tailoring: TailoringConfig = TailoringConfig()
    # Your hand-labelled jobs for checking score quality (Stage 4c). Personal, so it stays private.
    labels_path: Path = Path("data/private/labels.yaml")
    # Tailored resume files (Stage 8e), one folder per job. Gitignored: your resume is in them.
    generated_path: Path = Path("generated")
    # This session's raw job data from company boards (FR-29), gzip-compressed. Gitignored; safe to
    # delete at any time (the next refresh fetches again).
    cache_path: Path = Path("data/cache")

    _check_groups = field_validator("keyword_groups")(_check_keyword_groups)


class ConfigError(Exception):
    """config.yaml (or a file it points to) is invalid; the message says which setting and why."""


def _read_yaml(path: Path) -> Any:
    try:
        return yaml.safe_load(path.read_text(encoding="utf-8"))
    except yaml.YAMLError as error:
        raise ConfigError(f"{path} isn't valid YAML: {error}") from None


def _validation_message(path: Path, error: ValidationError, model: type[BaseModel]) -> str:
    problems = "\n".join(
        f"  {'.'.join(map(str, e['loc'])) or '(top level)'}: {e['msg']}" for e in error.errors()
    )
    allowed = ", ".join(model.model_fields)
    return (
        f"{path} has invalid settings:\n{problems}\n"
        f"  fix: allowed settings are {allowed}; see config.example.yaml."
    )


def _resolve(path: Path, root: Path) -> Path:
    path = path.expanduser()  # allow "~/resume.yaml"
    return path if path.is_absolute() else root / path


def load_config(root: Path = REPO_ROOT) -> AppConfig:
    """Read `<root>/config.yaml`, or use defaults if it doesn't exist.

    Relative paths are resolved against `root`, not the current directory, so commands work
    no matter where they're run from.
    """
    path = root / CONFIG_FILE
    raw = _read_yaml(path) if path.exists() else None
    try:
        config = AppConfig.model_validate(raw or {})
    except ValidationError as error:
        raise ConfigError(_validation_message(path, error, AppConfig)) from None
    config.resume_path = _resolve(config.resume_path, root)
    config.database_path = _resolve(config.database_path, root)
    config.labels_path = _resolve(config.labels_path, root)
    config.generated_path = _resolve(config.generated_path, root)
    config.cache_path = _resolve(config.cache_path, root)
    if config.companies_file is not None:
        config.companies_file = _resolve(config.companies_file, root)
    if config.keyword_groups_file is not None:
        config.keyword_groups_file = _resolve(config.keyword_groups_file, root)
    config.scoring.skills_file = _resolve(config.scoring.skills_file, root)
    return config


def load_companies(config: AppConfig) -> CompanyBoards:
    """All company boards to fetch: the shared companies_file plus config.yaml's own `companies`."""
    if config.companies_file is None:
        return config.companies
    path = config.companies_file
    if not path.exists():
        raise ConfigError(
            f"companies_file {path} doesn't exist.\n"
            f"  fix: restore it from git, point companies_file at another file, or set it to null."
        )
    try:
        shared = CompanyBoards.model_validate(_read_yaml(path) or {})
    except ValidationError as error:
        raise ConfigError(_validation_message(path, error, CompanyBoards)) from None
    return shared.merged_with(config.companies)


def load_keyword_groups(config: AppConfig) -> list[list[str]]:
    """All keyword groups: the shared keyword_groups_file plus config.yaml's own."""
    if config.keyword_groups_file is None:
        return config.keyword_groups
    path = config.keyword_groups_file
    if not path.exists():
        raise ConfigError(
            f"keyword_groups_file {path} doesn't exist.\n"
            "  fix: restore it from git, point keyword_groups_file at another file, "
            "or set it to null."
        )
    try:
        shared = KeywordGroups.model_validate({"groups": _read_yaml(path) or []})
    except ValidationError as error:
        raise ConfigError(_validation_message(path, error, KeywordGroups)) from None
    return shared.groups + config.keyword_groups
