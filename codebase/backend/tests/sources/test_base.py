"""The shared Job model's own safety checks, which apply to every source."""

import pytest
from pydantic import ValidationError

from app.sources.greenhouse import GreenhouseSource
from tests.sources.helpers import load_fixture, raw_job

JOB = load_fixture("greenhouse.json")["jobs"][0]
source = GreenhouseSource(http=None, board="acme", company="Acme")  # type: ignore[arg-type]


def test_terminal_control_characters_are_removed() -> None:
    # An ESC sequence in a title could rewrite lines when the CLI prints the table.
    payload = {**JOB, "title": "Engineer\x1b]0;pwned\x07\x1b[2K", "location": {"name": "NYC\x9b"}}
    job = source.normalize(raw_job("greenhouse", payload))
    assert job.title == "Engineer]0;pwned[2K"
    assert job.location == "NYC"


def test_description_keeps_newlines_but_drops_control_characters() -> None:
    payload = {**JOB, "content": "&lt;p&gt;One\x1b[31m&lt;/p&gt;&lt;p&gt;Two&lt;/p&gt;"}
    assert source.normalize(raw_job("greenhouse", payload)).description == "One[31m\n\nTwo"


@pytest.mark.parametrize(
    "url",
    ["javascript:alert(document.cookie)", "data:text/html,<script>x</script>", "//no-scheme.com"],
)
def test_listing_url_must_be_http(url: str) -> None:
    with pytest.raises(ValidationError, match="must be http"):
        source.normalize(raw_job("greenhouse", {**JOB, "absolute_url": url}))
