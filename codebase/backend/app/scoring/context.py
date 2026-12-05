"""Everything scoring needs about *you*, computed once per run instead of once per job."""

import hashlib
import json
from dataclasses import dataclass
from datetime import date

from app.config import ScoringConfig
from app.llm.base import Embedder
from app.models import Job
from app.resume.schema import MasterResume
from app.scoring.embeddings import resume_text
from app.scoring.keywords import resume_skills
from app.scoring.requirements import Candidate, build_candidate
from app.scoring.skills import SkillMatcher

# Bump when the matching rules in skills.py or the scoring rules (caps.py, score.py) change, so
# stored scores are recomputed (FR-12). 3: caps and the company-name exclusion.
MATCHER_VERSION = 3


def _digest(payload: object) -> str:
    text = json.dumps(payload, sort_keys=True, default=str)
    return hashlib.sha256(text.encode()).hexdigest()[:16]


@dataclass
class ScoringContext:
    config: ScoringConfig
    resume: MasterResume
    matcher: SkillMatcher
    have: set[str]  # dictionary skills the resume shows
    candidate: Candidate
    resume_version: str  # changes when the resume changes (FR-12)
    config_version: (
        str  # changes when weights, thresholds, skills, locations or the embed model change (FR-12)
    )
    resume_text: str  # what gets embedded for the semantic component
    embedder: Embedder | None = None  # None: score without the semantic component


def build_context(
    resume: MasterResume,
    config: ScoringConfig,
    matcher: SkillMatcher,
    search_locations: list[str],
    today: date,
    embedder: Embedder | None = None,
    job_types: list[str] | None = None,
) -> ScoringContext:
    # `today` is deliberately not in either version: years of experience drift by a day at a time,
    # and re-scoring everything daily would be noise. Run `rescore --force` after a long gap.
    return ScoringContext(
        config=config,
        resume=resume,
        matcher=matcher,
        have=resume_skills(resume, matcher),
        candidate=build_candidate(resume, search_locations, today, job_types),
        resume_version=resume_digest(resume),
        resume_text=resume_text(resume),
        embedder=embedder,
        config_version=_digest(
            {
                "scoring": config.model_dump(mode="json", exclude={"skills_file"}),
                "matcher": MATCHER_VERSION,
                "dictionary": sorted((skill.name, skill.signature) for skill in matcher.skills),
                "locations": search_locations,
                "job_types": sorted(job_types or []),
                # The embed model comes from .env, not ScoringConfig, but changes scores too.
                "embed_model": embedder.embed_model if embedder else None,
            }
        ),
    )


def resume_digest(resume: MasterResume) -> str:
    """Changes when anything in the resume does (the score's `resume_version`, FR-12)."""
    return _digest(resume.model_dump(mode="json"))


def job_version(job: Job) -> str:
    """Changes when what scoring reads from the job changes."""
    return _digest(
        [job.title, job.company, job.location, job.remote, job.employment_type, job.description]
    )
