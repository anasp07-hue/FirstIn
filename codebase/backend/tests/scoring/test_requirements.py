from datetime import date

import pytest

from app.scoring.requirements import (
    build_candidate,
    check_degree,
    check_job_type,
    check_location,
    check_seniority,
    check_work_authorization,
    check_years,
    degree_level_of,
    job_level,
    required_degree,
    required_years,
    requirements_fit,
    years_of_experience,
)
from app.scoring.types import Check
from tests.scoring.helpers import TODAY, make_job, make_resume


def candidate(**resume_overrides):  # type: ignore[no-untyped-def]
    return build_candidate(make_resume(**resume_overrides), [], TODAY)


def job_with(text: str, **fields):  # type: ignore[no-untyped-def]
    return make_job(description=text, **fields)


# --- years of experience -------------------------------------------------------------------


def test_years_of_experience_counts_ongoing_jobs_until_today() -> None:
    # Jun 2022 .. Oct 2026 inclusive = 53 months
    assert years_of_experience(make_resume(), TODAY) == pytest.approx(53 / 12)


def test_overlapping_jobs_are_counted_once() -> None:
    resume = make_resume(
        experience=[
            {"company": "A", "title": "Dev", "dates": "Jan 2020 – Dec 2020"},
            {"company": "B", "title": "Dev", "dates": "Jun 2020 – Dec 2021"},
        ]
    )
    assert years_of_experience(resume, TODAY) == pytest.approx(24 / 12)


def test_no_experience_is_zero_years() -> None:
    assert years_of_experience(make_resume(experience=[]), TODAY) == 0


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("5+ years of experience with Python", 5),
        ("3-5 years of professional experience", 3),
        ("Minimum 2 years working with data", 2),
        ("1+ years of Docker experience and 4+ years of Python experience", 4),
        ("We have been in business for 10 years", None),  # not about experience
        ("2+ years of experience is a plus", None),  # nice to have
        ("No experience needed", None),
    ],
)
def test_required_years_are_read_from_the_description(text: str, expected: int | None) -> None:
    assert required_years(text) == expected


def test_years_check_pass_partial_fail_and_n_a() -> None:
    me = candidate()  # about 4.4 years
    assert check_years(job_with("3+ years of experience"), me).status == "pass"
    assert check_years(job_with("6+ years of experience"), me).status == "partial"
    assert check_years(job_with("12+ years of experience"), me).status == "fail"
    assert check_years(job_with("Build things."), me).status == "n/a"


# --- degree ------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("degree", "level"),
    [
        ("B.S. Computer Science", 2),
        ("BSc Math", 2),
        ("Master of Science", 3),
        ("MS Data", 3),
        ("Ph.D. Physics", 4),
        ("Associate of Arts", 1),
        ("Diploma", 0),
    ],
)
def test_resume_degree_levels(degree: str, level: int) -> None:
    assert degree_level_of(degree) == level


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Bachelor's degree in Computer Science or related field", (2, False, False)),
        ("BS or MS in Computer Science", (2, False, False)),  # the lower of the two
        ("Bachelor's degree or equivalent experience", (2, True, False)),
        ("Master's degree required", (3, False, False)),
        ("Currently pursuing a Bachelor's degree", (2, False, True)),
        ("Bachelor's required; Master's preferred", (2, False, False)),
        ("PhD is a plus", None),
        ("MS Office skills", None),  # not a master's degree
    ],
)
def test_required_degree(text: str, expected: tuple[int, bool, bool] | None) -> None:
    assert required_degree(text) == expected


def test_degree_check_outcomes() -> None:
    me = candidate()  # finished a B.S.
    assert check_degree(job_with("Bachelor's degree"), me).status == "pass"
    one_above = check_degree(job_with("Master's degree required"), me)
    assert (one_above.status, one_above.fit) == ("partial", 0.4)
    soft = check_degree(job_with("Master's degree or equivalent experience"), me)
    assert (soft.status, soft.fit) == ("partial", 0.7)
    assert check_degree(job_with("PhD required"), me).status == "fail"
    assert check_degree(job_with("Build things."), me).status == "n/a"


def test_degree_in_progress_counts_for_students() -> None:
    student = candidate(education=[{"school": "U", "degree": "B.S. CS", "dates": "2023 – Present"}])
    plain = check_degree(job_with("Bachelor's degree required"), student)
    assert (plain.status, plain.fit) == ("partial", 0.7)
    pursuing = check_degree(job_with("Currently pursuing a Bachelor's degree"), student)
    assert (pursuing.status, pursuing.fit) == ("pass", 1.0)


def test_no_education_listed_is_unknown_not_a_failure() -> None:
    check = check_degree(job_with("Bachelor's degree"), candidate(education=[]))
    assert (check.status, check.fit) == ("unknown", None)


# --- location / remote --------------------------------------------------------------------


def test_remote_jobs_pass_unless_you_said_no_remote() -> None:
    remote = make_job(remote=True, location="Anywhere")
    assert check_location(remote, candidate()).status == "pass"
    no_remote = candidate(
        application_info={"open_to_remote": False, "preferred_locations": ["Seattle"]}
    )
    assert check_location(remote, no_remote).status == "partial"  # Anywhere isn't Seattle


def test_remote_in_the_location_text_counts_when_the_flag_is_unknown() -> None:
    job = make_job(remote=None, location="Remote (US)")
    assert check_location(job, candidate()).status == "pass"


def test_preferred_location_match_is_whole_word() -> None:
    assert check_location(make_job(location="Seattle, WA"), candidate()).status == "pass"
    assert check_location(make_job(location="Seattleton"), candidate()).status != "pass"


def test_other_city_depends_on_willingness_to_relocate() -> None:
    other = make_job(location="Austin, TX")

    def me(relocate: bool | None):  # type: ignore[no-untyped-def]
        return candidate(
            application_info={"preferred_locations": ["Seattle"], "willing_to_relocate": relocate}
        )

    assert (check_location(other, me(True)).status, check_location(other, me(True)).fit) == (
        "partial",
        0.6,
    )
    assert check_location(other, me(False)).status == "fail"
    assert check_location(other, me(None)).fit == 0.3


def test_location_is_unknown_without_data() -> None:
    assert check_location(make_job(location=None), candidate()).status == "unknown"
    nowhere = candidate(application_info=None)
    assert check_location(make_job(location="Austin"), nowhere).status == "unknown"


def test_search_locations_from_config_count_as_preferred() -> None:
    me = build_candidate(make_resume(application_info=None), ["Austin"], TODAY)
    assert check_location(make_job(location="Austin, TX"), me).status == "pass"


# --- work authorization --------------------------------------------------------------------


def auth(text: str, **info):  # type: ignore[no-untyped-def]
    me = candidate(application_info=info or None)
    return check_work_authorization(job_with(text), me)


def test_no_sponsorship_is_a_fail_when_you_need_it_and_a_pass_when_you_dont() -> None:
    text = "We are unable to sponsor visas for this role."
    assert auth(text, needs_sponsorship=True).status == "fail"
    assert auth(text, needs_sponsorship=False).status == "pass"


def test_unknown_sponsorship_need_is_neutral() -> None:
    check = auth("We do not offer visa sponsorship.")
    assert (check.status, check.fit) == ("unknown", None)


def test_authorized_in_the_job_country_means_no_sponsorship_needed() -> None:
    me = candidate(application_info={"authorized_countries": ["Canada"]})
    job = make_job(location="Toronto, Canada", description="No visa sponsorship available.")
    assert check_work_authorization(job, me).status == "pass"


@pytest.mark.parametrize(
    "text",
    [
        "No sponsorship.",
        "We will not sponsor work visas.",
        "Sponsorship is not available.",
        "Candidates must work without visa sponsorship.",
    ],
)
def test_no_sponsorship_phrases(text: str) -> None:
    assert auth(text, needs_sponsorship=True).status == "fail"


def test_must_be_authorized_to_work_is_only_partial_if_you_need_sponsorship() -> None:
    text = "Must be authorized to work in the United States."
    assert auth(text, needs_sponsorship=False).status == "pass"
    assert auth(text, needs_sponsorship=True).fit == 0.5


def test_citizenship_required() -> None:
    text = "Must be a U.S. citizen."
    assert auth(text, work_authorization="US citizen").status == "pass"
    assert auth(text, work_authorization="F-1 OPT").status == "fail"
    assert auth(text).status == "unknown"


def test_security_clearance_is_a_partial_miss() -> None:
    check = auth("Active Secret clearance required.", needs_sponsorship=False)
    assert (check.status, check.fit) == ("partial", 0.3)


def test_nothing_asked_is_n_a() -> None:
    assert auth("Build things.", needs_sponsorship=True).status == "n/a"


# --- seniority -----------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("title", "level"),
    [
        ("Software Engineering Intern", 0),
        ("Junior Developer", 1),
        ("Associate Data Analyst", 1),
        ("Software Engineer II", 2),
        ("Senior Software Engineer", 3),
        ("Staff Engineer", 4),
        ("Engineering Manager", 4),
        ("Software Engineer", None),
    ],
)
def test_title_seniority(title: str, level: int | None) -> None:
    assert job_level(make_job(title=title)) == level


def test_seniority_can_come_from_the_description_or_job_type() -> None:
    assert job_level(make_job(description="This is an entry-level role.")) == 1
    assert job_level(make_job(title="Data Role", employment_type="internship")) == 0


def test_seniority_fit() -> None:
    mid = candidate()  # about 4.4 years: mid-level
    assert check_seniority(make_job(title="Software Engineer II"), mid).fit == 1.0
    assert check_seniority(make_job(title="Senior Software Engineer"), mid).fit == 0.5
    assert check_seniority(make_job(title="Principal Engineer"), mid).fit == 0.0
    assert check_seniority(make_job(title="Junior Developer"), mid).fit == 0.7
    assert check_seniority(make_job(title="Software Engineering Intern"), mid).fit == 0.4
    assert check_seniority(make_job(title="Software Engineer"), mid).status == "unknown"


def test_students_fit_internships_and_entry_roles() -> None:
    student = candidate(
        experience=[],
        education=[{"school": "U", "degree": "B.S. CS", "dates": "2023 – Present"}],
    )
    assert check_seniority(make_job(title="Software Intern"), student).fit == 1.0
    assert check_seniority(make_job(title="Junior Developer"), student).fit == 1.0


# --- combining -----------------------------------------------------------------------------


def _check(fit: float | None) -> Check:
    return Check(name="x", status="pass", fit=fit, detail="")


def test_one_clear_miss_pulls_requirements_down() -> None:
    assert requirements_fit([_check(1.0), _check(1.0), _check(0.0)]) == pytest.approx(
        (2 / 3) * 0.5 + 0.0
    )


def test_all_passes_fit_perfectly_and_unknowns_are_ignored() -> None:
    assert requirements_fit([_check(1.0), _check(None), _check(1.0)]) == 1.0


def test_nothing_judged_means_no_requirements_score() -> None:
    assert requirements_fit([_check(None)]) is None
    assert requirements_fit([]) is None


def test_today_is_a_parameter() -> None:
    later = years_of_experience(make_resume(), date(2030, 1, 1))
    assert later > years_of_experience(make_resume(), TODAY)


# --- regressions from the code review --------------------------------------------------------


@pytest.mark.parametrize(
    ("title", "level"),
    [
        ("Software Engineer I", 1),
        ("Data Analyst I", 1),
        ("Solutions Architect Intern", 0),
        ("Product Manager Intern", 0),
        ("Associate Engineering Manager", 1),
    ],
)
def test_title_levels_regressions(title: str, level: int) -> None:
    assert job_level(make_job(title=title)) == level


def test_scrum_master_is_not_a_masters_degree() -> None:
    assert required_degree("Experience as a Scrum Master") is None
    assert required_degree("Master data management") is None
    assert required_degree("Master's degree required") == (3, False, False)
    assert required_degree("Master of Science in CS") == (3, False, False)


def test_citizenship_wording_that_welcomes_others_is_not_a_restriction() -> None:
    open_ = "U.S. citizens and permanent residents welcome."
    assert auth(open_, work_authorization="F-1 OPT").status == "n/a"
    assert auth("Open to non-U.S. citizens.", work_authorization="F-1 OPT").status == "n/a"
    assert auth("We focus citizen engagement.", work_authorization="F-1 OPT").status == "n/a"
    assert auth("Must be a U.S. citizen.", work_authorization="F-1 OPT").status == "fail"


def wants(*job_types: str):  # type: ignore[no-untyped-def]
    return build_candidate(make_resume(), [], TODAY, list(job_types))


def test_job_type_does_not_apply_without_a_preference() -> None:
    check = check_job_type(make_job(employment_type="full-time"), wants())
    assert (check.status, check.fit) == ("n/a", None)


def test_job_type_matches_and_mismatches() -> None:
    intern = make_job(employment_type="internship")
    full = make_job(employment_type="full-time")
    assert check_job_type(intern, wants("internship")).fit == 1.0
    assert check_job_type(full, wants("internship")).fit == 0.0
    assert check_job_type(full, wants("internship", "full-time")).fit == 1.0


def test_an_undecided_job_type_counts_as_full_time() -> None:
    job = make_job(employment_type=None)
    assert check_job_type(job, wants("full-time")).fit == 1.0
    missed = check_job_type(job, wants("internship"))
    assert missed.fit == 0.0 and "assumed" in missed.detail


@pytest.mark.parametrize(
    "text",
    ["Location: Cambridge, MA, hybrid", "Jackson, MS, remote", "Boston, BA, hybrid"],
)
def test_state_codes_are_not_degrees(text: str) -> None:
    assert required_degree(text) is None


def test_slash_and_or_degree_lists_still_count() -> None:
    assert required_degree("BS/MS in Computer Science")[0] == 2  # type: ignore[index]
    assert required_degree("MS in Statistics required")[0] == 3  # type: ignore[index]


def test_a_job_that_ends_in_the_future_only_counts_up_to_today() -> None:
    resume = make_resume(
        experience=[{"company": "A", "title": "Eng", "dates": "Jun 2026 – Mar 2027"}]
    )
    assert years_of_experience(resume, date(2026, 10, 1)) == pytest.approx(4 / 12 + 1 / 12)


def test_years_pattern_is_not_quadratic_on_whitespace() -> None:
    import time

    start = time.perf_counter()
    required_years("experience 3-5" + " " * 60_000 + "x")
    required_years("experience 1" + " " * 60_000 + "x")
    assert time.perf_counter() - start < 1.0
