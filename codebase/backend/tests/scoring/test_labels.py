from pathlib import Path

import pytest
import yaml
from sqlmodel import Session

from app.models import JobSourceLink, MatchScore
from app.scoring.labels import Labelled, LabelsError, load_labels, pick_sample, write_sheet
from tests.scoring.helpers import NOW, make_job


def test_sample_spreads_over_the_score_range() -> None:
    rows = [(i, i) for i in range(100)]  # score equals id
    picked = pick_sample(rows, 10, bins=5)
    assert len(picked) == len(set(picked)) == 10
    for low in range(0, 100, 20):  # two from each fifth
        assert sum(low <= job_id < low + 20 for job_id in picked) == 2


def test_sample_is_repeatable_and_handles_small_sets() -> None:
    rows = [(i, i) for i in range(12)]
    assert pick_sample(rows, 10, seed=1) == pick_sample(rows, 10, seed=1)
    assert sorted(pick_sample(rows, 50)) == list(range(12))  # asks for more than exist


def add_scored(session: Session, count: int, closed: set[int] = frozenset()) -> None:  # type: ignore[assignment]
    for i in range(1, count + 1):
        session.add(
            make_job(
                id=i,
                canonical_key=f"k{i}",
                closed_at=NOW if i in closed else None,
                description="d" * 3000,
            )
        )
        session.add(
            JobSourceLink(
                job_id=i,
                source="s",
                board="b",
                external_id=str(i),
                url=f"https://x/{i}",
                first_seen_at=NOW,
                last_seen_at=NOW,
            )
        )
        session.add(
            MatchScore(
                job_id=i,
                total=i,
                priority="low",
                explanation_json={},
                resume_version="r",
                config_version="c",
                job_version="j",
                scored_at=NOW,
            )
        )
    session.commit()


def test_sheet_hides_scores_skips_closed_jobs_and_trims_text(
    session: Session, tmp_path: Path
) -> None:
    add_scored(session, 20, closed={3})
    path = tmp_path / "private" / "labels.yaml"
    assert write_sheet(session, path, 10) == 10
    text = path.read_text()
    entries = yaml.safe_load(text)
    assert 3 not in {e["job_id"] for e in entries}
    assert all(e["url"].startswith("https://x/") and len(e["description"]) == 1500 for e in entries)
    assert "total" not in text and "score" not in text.split("\n\n", 1)[1]


def write(path: Path, *labels: str) -> Path:
    path.write_text(
        yaml.safe_dump([{"job_id": i + 1, "label": label} for i, label in enumerate(labels)])
    )
    return path


def test_load_labels_skips_blank_and_normalises(tmp_path: Path) -> None:
    labels = load_labels(write(tmp_path / "l.yaml", "good", "", " BAD "))
    assert labels == [Labelled(1, "good"), Labelled(3, "bad")]


def test_load_labels_reports_mistakes(tmp_path: Path) -> None:
    with pytest.raises(LabelsError, match="maybe"):
        load_labels(write(tmp_path / "l.yaml", "maybe"))
    with pytest.raises(LabelsError, match="label-sheet"):
        load_labels(tmp_path / "missing.yaml")


def test_load_labels_rejects_non_mapping_items(tmp_path: Path) -> None:
    path = tmp_path / "l.yaml"
    path.write_text("- just a string\n")
    with pytest.raises(LabelsError, match="job_id and label"):
        load_labels(path)


def test_overwriting_a_sheet_keeps_a_backup_of_your_labels(
    session: Session, tmp_path: Path
) -> None:
    add_scored(session, 12)
    path = tmp_path / "labels.yaml"
    write_sheet(session, path, 5)
    path.write_text("# my hand-made labels\n")
    write_sheet(session, path, 5)
    assert (tmp_path / "labels.yaml.bak").read_text() == "# my hand-made labels\n"
    assert not (tmp_path / "labels.yaml.tmp").exists()
    assert yaml.safe_load(path.read_text())
