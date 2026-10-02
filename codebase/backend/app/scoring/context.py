"""Everything scoring needs about *you*, computed once per run instead of once per job."""

import hashlib
import json
from dataclasses import dataclass
from datetime import date

from app.config import ScoringConfig
from app.models import Job
from app.resume.schema import MasterResume
from app.scoring.keywords import resume_skills
from app.scoring.requirements import Candidate, build_candidate
from app.scoring.skills import SkillMatcher


def _digest(payload: object) -> str:
    text = json.dumps(payload, sort_keys=True, default=str)
    return hashlib.sha256(text.encode()).hexdigest()[:16]


@dataclass
class ScoringContext:
    config: ScoringConfig
    matcher: SkillMatcher
    have: set[str]  # dictionary skills the resume shows
    candidate: Candidate
    resume_version: str  # changes when the resume changes (FR-12)
    config_version: str  # changes when weights, thresholds, skills or locations change (FR-12)


def build_context(
    resume: MasterResume,
    config: ScoringConfig,
    matcher: SkillMatcher,
    search_locations: list[str],
    today: date,
) -> ScoringContext:
    # `today` is deliberately not in either version: years of experience drift by a day at a time,
    # and re-scoring everything daily would be noise. Run `rescore --force` after a long gap.
    return ScoringContext(
        config=config,
        matcher=matcher,
        have=resume_skills(resume, matcher),
        candidate=build_candidate(resume, search_locations, today),
        resume_version=_digest(resume.model_dump(mode="json")),
        config_version=_digest(
            {
                "scoring": config.model_dump(mode="json", exclude={"skills_file"}),
                "dictionary": sorted((skill.name, skill.signature) for skill in matcher.skills),
                "locations": search_locations,
            }
        ),
    )


def job_version(job: Job) -> str:
    """Changes when what scoring reads from the job changes."""
    return _digest(
        [job.title, job.company, job.location, job.remote, job.employment_type, job.description]
    )
