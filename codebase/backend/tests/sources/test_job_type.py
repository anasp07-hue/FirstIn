import pytest

from app.sources.job_type import classify_job_type


@pytest.mark.parametrize(
    ("title", "source_type", "expected"),
    [
        # the title wins for internships and part-time
        ("Software Engineer Intern", "Full-time", "internship"),
        ("Software Developer Intern/Co-op, Backend", None, "internship"),
        ("Summer Internship - Data", None, "internship"),
        ("Engineering Co-op", None, "internship"),
        ("Barista (Part-time)", None, "part-time"),
        ("Part Time Tutor", None, "part-time"),
        # ...but whole words only
        ("Internal Tools Engineer", None, None),
        ("International Sales Lead", None, None),
        # titles never decide contracts: this is a full-time job about contracts
        ("Contracts Manager", None, None),
        # the source's own field, in each source's wording
        ("Engineer", "Full-time", "full-time"),
        ("Engineer", "FullTime", "full-time"),
        ("Engineer", "Permanent", "full-time"),
        ("Engineer", "PartTime", "part-time"),
        ("Engineer", "Intern", "internship"),
        ("Engineer", "Internship", "internship"),
        ("Engineer", "Contract", "contract"),
        ("Engineer", "Full Time Contractor", "contract"),  # contract beats full-time
        ("Engineer", "Fixed-Term", "contract"),
        ("Engineer", "Temporary", "contract"),
        ("Engineer", "Short Term", None),  # unknown wording stays undecided
        # nothing to go on
        ("Engineer", None, None),
    ],
)
def test_classify_job_type(title: str, source_type: str | None, expected: str | None) -> None:
    assert classify_job_type(title, source_type) == expected
