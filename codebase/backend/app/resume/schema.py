"""Pydantic models for the master resume (spec FR-1, FR-2).

The master resume is a career inventory: no list has a length limit. Unknown keys are rejected so
typos like `compnay:` fail loudly instead of being silently ignored.
"""

from typing import Annotated, Any

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, StringConstraints
from pydantic_core import PydanticCustomError

from app.resume.dates import EXAMPLES, DateParseError, DateRange, parse_date_range

NonEmptyStr = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]


def _to_date_range(value: Any) -> Any:
    if isinstance(value, DateRange):
        return value
    if isinstance(value, int) and not isinstance(value, bool):
        value = str(value)  # YAML reads `dates: 2020` as a number
    if not isinstance(value, str):
        raise PydanticCustomError(
            "date_format", "expected text like {examples}", {"examples": EXAMPLES}
        )
    try:
        return parse_date_range(value)
    except DateParseError as error:
        raise PydanticCustomError(
            "date_format",
            '"{value}" isn\'t a valid date range: {reason}',
            {"value": value, "reason": str(error)},
        ) from None


Dates = Annotated[DateRange, BeforeValidator(_to_date_range)]


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class Contact(StrictModel):
    name: NonEmptyStr
    email: NonEmptyStr
    phone: NonEmptyStr | None = None
    location: NonEmptyStr | None = None
    # Plain strings, not URL types: those rewrite what the user wrote (e.g. add a trailing slash).
    links: list[NonEmptyStr] = Field(default_factory=list)


class Education(StrictModel):
    school: NonEmptyStr
    degree: NonEmptyStr
    dates: Dates
    location: NonEmptyStr | None = None
    details: list[NonEmptyStr] = Field(default_factory=list)


class Experience(StrictModel):
    company: NonEmptyStr
    title: NonEmptyStr
    dates: Dates
    location: NonEmptyStr | None = None
    bullets: list[NonEmptyStr] = Field(default_factory=list)


class Project(StrictModel):
    name: NonEmptyStr
    link: NonEmptyStr | None = None
    dates: Dates | None = None
    bullets: list[NonEmptyStr] = Field(default_factory=list)


class ApplicationInfo(StrictModel):
    """Facts about you that job listings ask about (spec FR-1a). Everything is optional.

    Scoring reads these for the work-authorization and location checks; a blank means
    "unknown", which scores neutrally instead of counting against the job.
    """

    # Free text, as you'd answer a form: "US citizen", "F-1 OPT", "Permanent resident".
    work_authorization: NonEmptyStr | None = None
    # Countries where you can work without employer sponsorship, e.g. ["US"].
    authorized_countries: list[NonEmptyStr] = Field(default_factory=list)
    needs_sponsorship: bool | None = None
    open_to_remote: bool | None = None
    willing_to_relocate: bool | None = None
    preferred_locations: list[NonEmptyStr] = Field(default_factory=list)
    earliest_start: NonEmptyStr | None = None
    # Your own answers to standard form questions, e.g. {"How did you hear about us?": "A friend"}.
    answers: dict[NonEmptyStr, NonEmptyStr] = Field(default_factory=dict)


class MasterResume(StrictModel):
    contact: Contact
    summary: NonEmptyStr | None = None
    education: list[Education] = Field(default_factory=list)
    # Optional: a student or career-changer may only have projects.
    experience: list[Experience] = Field(default_factory=list)
    projects: list[Project] = Field(default_factory=list)
    # Free-form categories chosen by the user, e.g. {"languages": ["Python", "SQL"]}.
    skills: dict[NonEmptyStr, list[NonEmptyStr]] = Field(default_factory=dict)
    certifications: list[NonEmptyStr] = Field(default_factory=list)
    application_info: ApplicationInfo | None = None
