from datetime import date

import pytest

from app.resume.dates import DateParseError, DateRange, parse_date_range


@pytest.mark.parametrize(
    ("text", "start", "end"),
    [
        ("Jun 2022 – Present", date(2022, 6, 1), None),
        ("Sep 2020 – May 2022", date(2020, 9, 1), date(2022, 5, 1)),
        ("Sep 2020 - May 2022", date(2020, 9, 1), date(2022, 5, 1)),
        ("Sep 2020—May 2022", date(2020, 9, 1), date(2022, 5, 1)),
        ("September 2020 to May 2022", date(2020, 9, 1), date(2022, 5, 1)),
        ("Sept. 2020 – Current", date(2020, 9, 1), None),
        ("jan 2021 - now", date(2021, 1, 1), None),
        ("2018 – 2022", date(2018, 1, 1), date(2022, 12, 1)),
        ("May 2023", date(2023, 5, 1), date(2023, 5, 1)),
        ("2023", date(2023, 1, 1), date(2023, 12, 1)),
        ("  Mar 2019 – Mar 2019  ", date(2019, 3, 1), date(2019, 3, 1)),
    ],
)
def test_parses_accepted_formats(text: str, start: date, end: date | None) -> None:
    parsed = parse_date_range(text)
    assert (parsed.start, parsed.end) == (start, end)
    assert parsed.raw == text.strip()


@pytest.mark.parametrize(
    ("text", "reason"),
    [
        ("Jnu 2022 – Present", "isn't a month name"),
        ("2022 – 2018", "end date is before the start date"),
        ("Jun 2022 – Mar 2022", "end date is before the start date"),
        ("Present – 2022", "isn't a month and year"),
        ("Jun 22 – Present", "isn't a month and year"),
        ("2018 – 2020 – 2022", "start and end"),
        ("", "start and end"),
        ("summer 2021", "isn't a month name"),
    ],
)
def test_rejects_bad_dates_with_reason(text: str, reason: str) -> None:
    with pytest.raises(DateParseError, match=reason):
        parse_date_range(text)


def test_serializes_back_to_what_the_user_wrote() -> None:
    parsed = parse_date_range("2018 – 2022")
    assert isinstance(parsed, DateRange)
    assert parsed.model_dump() == "2018 – 2022"
