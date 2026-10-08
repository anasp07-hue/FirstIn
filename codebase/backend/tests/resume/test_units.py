from pathlib import Path

from app.resume.loader import load_resume
from app.resume.units import resume_units
from app.scoring.keywords import resume_skills
from tests.scoring.helpers import make_resume, matcher

EXAMPLE = Path(__file__).resolve().parents[4] / "data" / "master_resume.example.yaml"


def test_every_piece_has_a_stable_id_and_a_label() -> None:
    resume = make_resume(
        summary="Engineer.",
        projects=[{"name": "Tracker", "bullets": ["A Go app"]}],
        certifications=["AWS Cloud Practitioner"],
    )
    units = {u.ref: u for u in resume_units(resume)}
    assert list(units) == [
        "summary",
        "E1",
        "E1.1",
        "E1.2",
        "P1",
        "P1.1",
        "skills.languages",
        "skills.tools",
        "C1",
    ]
    assert units["E1"].text == "Software Engineer"
    assert units["E1.2"].label == "Software Engineer at Acme, bullet 2"
    assert units["P1.1"].label == "Tracker, bullet 1"
    assert units["skills.tools"].text == "Docker\nPostgreSQL"


def test_the_pieces_hold_every_skill_scoring_reads() -> None:
    for resume in (make_resume(), load_resume(EXAMPLE)):
        found = {s for u in resume_units(resume) for s in matcher().find(u.text)}
        assert found == resume_skills(resume, matcher())
        assert "Python" in found
