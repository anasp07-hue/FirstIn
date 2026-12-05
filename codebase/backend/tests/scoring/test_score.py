import pytest

from app.config import EvidenceConfig, PriorityThresholds, ScoreWeights, ScoringConfig
from app.scoring.priority import combine, priority_for
from app.scoring.score import score_job
from app.scoring.types import Priority
from tests.scoring.helpers import NO_EVIDENCE_LIMITS, make_ctx, make_job, make_resume

THRESHOLDS = PriorityThresholds(high=75, medium=50)  # pinned: the defaults get tuned


@pytest.mark.parametrize(
    ("total", "expected"),
    [
        (100, Priority.HIGH),
        (75, Priority.HIGH),
        (74, Priority.MEDIUM),
        (50, Priority.MEDIUM),
        (49, Priority.LOW),
        (0, Priority.LOW),
    ],
)
def test_priority_boundaries(total: int, expected: Priority) -> None:
    assert priority_for(total, THRESHOLDS) == expected


def test_priority_follows_config_thresholds() -> None:
    custom = PriorityThresholds(high=90, medium=60)
    assert priority_for(89, custom) == Priority.MEDIUM
    assert priority_for(90, custom) == Priority.HIGH
    assert priority_for(59, custom) == Priority.LOW


def test_thresholds_must_be_ordered() -> None:
    with pytest.raises(ValueError, match="above medium"):
        PriorityThresholds(high=50, medium=50)


def test_weights_cannot_all_be_zero() -> None:
    with pytest.raises(ValueError, match="at least one weight"):
        ScoringConfig(weights=ScoreWeights(semantic=0, keyword=0, requirements=0))


def test_combine_is_a_weighted_average() -> None:
    weights = ScoreWeights(semantic=0.5, keyword=0.3, requirements=0.2)
    total, shares = combine({"semantic": 1.0, "keyword": 0.0, "requirements": 0.5}, weights)
    assert total == 60  # 0.5*1 + 0.3*0 + 0.2*0.5
    assert shares == pytest.approx({"semantic": 0.5, "keyword": 0.3, "requirements": 0.2})


def test_a_missing_component_hands_its_weight_to_the_others() -> None:
    weights = ScoreWeights(semantic=0.4, keyword=0.4, requirements=0.2)
    total, shares = combine({"semantic": None, "keyword": 1.0, "requirements": 0.0}, weights)
    assert total == 67  # (0.4*1 + 0.2*0) / 0.6, rounded
    assert shares == pytest.approx({"keyword": 2 / 3, "requirements": 1 / 3})


def test_no_components_scores_zero() -> None:
    assert combine({"semantic": None, "keyword": None, "requirements": None}, ScoreWeights()) == (
        0,
        {},
    )


def test_rounding_is_half_up() -> None:
    weights = ScoreWeights(semantic=0, keyword=1, requirements=0)
    assert combine({"keyword": 0.745, "semantic": None, "requirements": None}, weights)[0] == 75
    assert combine({"keyword": 0.744, "semantic": None, "requirements": None}, weights)[0] == 74


STRONG = """Requirements:
- 3+ years of experience with Python, SQL and Docker
- Bachelor's degree in Computer Science
Nice to have:
- AWS
"""
WEAK = """Requirements:
- 8+ years of experience with Go, Kubernetes, Terraform and Kafka
- Master's degree required
- We do not offer visa sponsorship.
"""


def test_a_strong_match_is_high_priority() -> None:
    result = score_job(make_job(description=STRONG), make_ctx(config=NO_EVIDENCE_LIMITS))
    assert result.keyword == 1.0
    assert result.total >= 90
    assert result.priority == Priority.HIGH
    assert result.semantic is None
    assert result.explanation.missing_required == []
    assert "Python" in result.explanation.matched_required


def test_a_weak_match_is_low_priority_and_lists_gaps() -> None:
    result = score_job(make_job(title="Principal Engineer", description=WEAK), make_ctx())
    assert result.priority == Priority.LOW
    assert set(result.explanation.missing_required) == {
        "Go",
        "Kubernetes",
        "Terraform",
        "Apache Kafka",
    }
    assert "Missing required: Go" in result.explanation.summary


def test_good_jobs_outrank_bad_ones() -> None:
    ctx = make_ctx()
    good = score_job(make_job(description=STRONG), ctx).total
    bad = score_job(make_job(description=WEAK), ctx).total
    assert good > bad


def test_the_explanation_names_unknowns_and_the_weights_used() -> None:
    result = score_job(make_job(description="Requirements:\n- Python"), make_ctx())
    explanation = result.explanation
    assert "Couldn't judge" in explanation.summary
    assert set(explanation.weights_used) == {"keyword", "requirements"}
    assert sum(explanation.weights_used.values()) == pytest.approx(1.0, abs=0.01)
    assert {c.name for c in explanation.checks} == {
        "years",
        "degree",
        "location",
        "work authorization",
        "seniority",
        "job type",
    }


def test_a_listing_with_nothing_to_compare_scores_zero_with_a_reason() -> None:
    ctx = make_ctx(make_resume(application_info=None, education=[]))
    job = make_job(description="Join us.", location=None, remote=None)
    result = score_job(job, ctx)
    assert result.total == 0
    assert result.priority == Priority.LOW
    assert "no skills or requirements" in result.explanation.summary


def test_semantic_similarity_joins_the_total_when_supplied() -> None:
    ctx = make_ctx(config=NO_EVIDENCE_LIMITS)
    job = make_job(description=STRONG)
    without = score_job(job, ctx)
    with_low = score_job(job, ctx, semantic=0.0)
    assert with_low.total < without.total
    assert "semantic" in with_low.explanation.weights_used


def test_weights_change_the_outcome() -> None:
    job = make_job(description=WEAK)
    keyword_only = ScoringConfig(weights=ScoreWeights(semantic=0, keyword=1, requirements=0))
    req_only = ScoringConfig(weights=ScoreWeights(semantic=0, keyword=0, requirements=1))
    a = score_job(job, make_ctx(config=keyword_only))
    b = score_job(job, make_ctx(config=req_only))
    assert a.total == round(a.keyword * 100)
    assert b.total == round(b.requirements * 100)


# --- caps (app/scoring/caps.py) ------------------------------------------------------------

LONG_STRONG = STRONG + "\nAbout us: " + "We build tools for teams. " * 50


def test_a_full_strong_listing_is_not_capped() -> None:
    result = score_job(make_job(description=LONG_STRONG), make_ctx())
    assert result.priority == Priority.HIGH
    assert result.explanation.caps == []
    assert result.explanation.uncapped_total is None


def test_a_short_listing_is_at_most_medium_and_says_why() -> None:
    ctx = make_ctx()
    result = score_job(make_job(description=STRONG), ctx)  # strong but 126 characters
    high = ctx.config.priority_thresholds.high
    assert result.total == high - 1
    assert result.priority == Priority.MEDIUM
    assert result.explanation.uncapped_total is not None
    assert result.explanation.uncapped_total >= high
    assert "little evidence" in result.explanation.caps[0]
    assert f"capped at {high - 1}" in result.explanation.summary


def test_a_long_listing_naming_few_skills_is_capped() -> None:
    text = "Requirements:\n- Python\n" + "We value curiosity and kindness. " * 60
    result = score_job(make_job(description=text), make_ctx())
    assert "1 known skill in" in result.explanation.caps[0]
    assert result.priority != Priority.HIGH


def test_a_cap_that_does_not_lower_the_score_is_not_reported() -> None:
    result = score_job(make_job(title="Principal Engineer", description=WEAK), make_ctx())
    assert result.priority == Priority.LOW
    assert result.explanation.caps == []


def test_the_company_name_is_not_counted_as_a_skill() -> None:
    text = "Requirements:\n- Python and Docker\n- Experience with Figma"
    figma = score_job(make_job(company="Figma", description=text), make_ctx())
    other = score_job(make_job(company="Acme", description=text), make_ctx())
    listed = lambda r: r.explanation.matched_required + r.explanation.missing_required  # noqa: E731
    assert "Figma" not in listed(figma)
    assert "Figma" in listed(other)


def test_only_the_whole_company_name_is_removed() -> None:
    text = "Requirements:\n- iOS apps in Swift\n- Python"
    result = score_job(make_job(company="Swift Navigation", description=text), make_ctx())
    assert "Swift" in result.explanation.missing_required + result.explanation.matched_required


def test_a_job_type_you_do_not_search_for_is_at_most_low() -> None:
    # Keyword-only weights, so the failed check itself doesn't already pull the total down.
    config = NO_EVIDENCE_LIMITS.model_copy(
        update={"weights": ScoreWeights(semantic=0, keyword=1, requirements=0)}
    )
    ctx = make_ctx(config=config, job_types=["internship"])
    job = make_job(description=STRONG, employment_type="full-time")
    result = score_job(job, ctx)
    assert result.total == ctx.config.priority_thresholds.medium - 1
    assert result.priority == Priority.LOW
    assert result.explanation.caps == ["not a job type you search for"]


def test_evidence_limits_come_from_config() -> None:
    loose = ScoringConfig(evidence=EvidenceConfig(min_skills=1, min_chars=50))
    result = score_job(make_job(description=STRONG), make_ctx(config=loose))
    assert result.explanation.caps == []
