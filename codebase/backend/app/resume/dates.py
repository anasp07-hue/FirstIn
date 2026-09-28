"""Parse human-readable date ranges like "Jun 2022 – Present" into start/end months.

The resume keeps dates as the user wrote them (`raw`) so they render unchanged, but later stages
need real dates to compute years of experience, so we parse them here, at the edge.
"""

import calendar
import re
from datetime import date

from pydantic import BaseModel, ConfigDict, model_serializer

EXAMPLES = '"Jun 2022 – Present", "Sep 2020 - May 2022", "2018 – 2022", or "May 2023"'

# "jan"/"january" -> 1, ... plus the common "sept".
MONTHS: dict[str, int] = {"sept": 9}
for number in range(1, 13):
    MONTHS[calendar.month_name[number].lower()] = number
    MONTHS[calendar.month_abbr[number].lower()] = number

ONGOING = {"present", "current", "now"}

# en dash, em dash, hyphen, or the word "to"
SEPARATOR = re.compile(r"\s*(?:–|—|-|\bto\b)\s*", re.IGNORECASE)
MONTH_YEAR = re.compile(r"^(?:([a-z]+)\.?\s+)?(\d{4})$", re.IGNORECASE)


class DateParseError(ValueError):
    """The text isn't a date range we understand; the message says why."""


class DateRange(BaseModel):
    """A parsed date range. Dates are the 1st of the month; `end=None` means ongoing."""

    model_config = ConfigDict(frozen=True)

    raw: str
    start: date
    end: date | None

    @model_serializer
    def _as_raw(self) -> str:
        # Written back out exactly as the user typed it.
        return self.raw


def _parse_point(text: str, *, is_end: bool) -> date:
    match = MONTH_YEAR.match(text)
    if not match:
        raise DateParseError(f'"{text}" isn\'t a month and year')
    month_name, year = match.group(1), int(match.group(2))
    if month_name is None:
        # Year only: a start means January, an end means December.
        return date(year, 12 if is_end else 1, 1)
    month = MONTHS.get(month_name.lower())
    if month is None:
        raise DateParseError(f'"{month_name}" isn\'t a month name')
    return date(year, month, 1)


def parse_date_range(text: str) -> DateRange:
    """Parse "Jun 2022 – Present", "2018 – 2022", "May 2023" (single date: start = end), ..."""
    raw = text.strip()
    parts = SEPARATOR.split(raw)
    if not raw or len(parts) > 2:
        raise DateParseError("expected one date or a start and end separated by a dash")

    start = _parse_point(parts[0], is_end=False)
    end: date | None
    if len(parts) == 1:
        # A single date, e.g. a graduation month: "May 2023" is May–May, "2023" is Jan–Dec.
        end = _parse_point(parts[0], is_end=True)
    elif parts[1].lower() in ONGOING:
        end = None
    else:
        end = _parse_point(parts[1], is_end=True)

    if end is not None and end < start:
        raise DateParseError("the end date is before the start date")
    return DateRange(raw=raw, start=start, end=end)
