"""Builders shared by the scoring tests."""

from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

from app.config import EvidenceConfig, ScoringConfig
from app.llm import Embedder
from app.models import Job
from app.resume.schema import MasterResume
from app.scoring.context import ScoringContext, build_context
from app.scoring.skills import SkillMatcher, load_matcher

TODAY = date(2026, 10, 1)
NOW = datetime(2026, 10, 1, tzinfo=UTC)
SKILLS_FILE = Path(__file__).resolve().parents[4] / "data" / "skills.yaml"


# The made-up listings in tests are a few lines long; tests that aren't about the little-evidence
# cap (app/scoring/caps.py) score with it off.
NO_EVIDENCE_LIMITS = ScoringConfig(evidence=EvidenceConfig(min_skills=0, min_chars=0))


def matcher() -> SkillMatcher:
    return load_matcher(SKILLS_FILE, {})


def make_resume(**overrides: Any) -> MasterResume:
    data: dict[str, Any] = {
        "contact": {"name": "Jordan Example", "email": "j@example.com"},
        "education": [
            {"school": "State U", "degree": "B.S. Computer Science", "dates": "2018 – 2022"}
        ],
        "experience": [
            {
                "company": "Acme",
                "title": "Software Engineer",
                "dates": "Jun 2022 – Present",
                "bullets": ["Built data pipelines in Python and SQL on AWS", "Used Docker and Git"],
            }
        ],
        "skills": {"languages": ["Python", "SQL", "TypeScript"], "tools": ["Docker", "PostgreSQL"]},
        "application_info": {
            "needs_sponsorship": False,
            "open_to_remote": True,
            "preferred_locations": ["Seattle"],
        },
    }
    data.update(overrides)
    return MasterResume.model_validate(data)


def make_job(**overrides: Any) -> Job:
    fields: dict[str, Any] = {
        "id": 1,
        "canonical_key": "acme|engineer|seattle",
        "title": "Software Engineer",
        "company": "Acme",
        "location": "Seattle, WA",
        "remote": False,
        "description": "Build things.",
        "first_seen_at": NOW,
    }
    fields.update(overrides)
    return Job(**fields)


def make_ctx(
    resume: MasterResume | None = None,
    config: ScoringConfig | None = None,
    locations: list[str] | None = None,
    embedder: Embedder | None = None,
    job_types: list[str] | None = None,
) -> ScoringContext:
    return build_context(
        resume or make_resume(),
        config or ScoringConfig(),
        matcher(),
        locations or [],
        TODAY,
        embedder,
        job_types,
    )
