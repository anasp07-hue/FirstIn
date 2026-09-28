from pathlib import Path

import pytest

from app.config import REPO_ROOT
from app.resume.__main__ import EXIT_INVALID, EXIT_NOT_FOUND, EXIT_OK, main

FIXTURES = Path(__file__).parent / "fixtures"
EXAMPLE = REPO_ROOT / "data" / "master_resume.example.yaml"


def test_check_valid_prints_summary(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["check", str(EXAMPLE)]) == EXIT_OK
    out = capsys.readouterr().out
    assert "valid master resume" in out
    assert "2 roles, 4 bullets" in out


def test_check_invalid_prints_errors(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["check", str(FIXTURES / "missing_field.yaml")]) == EXIT_INVALID
    err = capsys.readouterr().err
    assert "1 problem(s)" in err
    assert "experience[1].dates" in err


def test_check_missing_file_hints_to_copy_example(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["check", str(tmp_path / "missing.yaml")]) == EXIT_NOT_FOUND
    err = capsys.readouterr().err
    assert "cp " in err
    assert "master_resume.example.yaml" in err


def test_check_default_path_comes_from_config(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """With no path argument, the path from config is used (never data/private in tests)."""
    from app.config import load_config
    from app.resume import __main__ as cli

    (tmp_path / "config.yaml").write_text(f"resume_path: {EXAMPLE}\n")
    monkeypatch.setattr(cli, "load_config", lambda: load_config(tmp_path))
    assert main(["check"]) == EXIT_OK
    assert str(EXAMPLE) in capsys.readouterr().out


def test_check_bad_config_prints_error_not_traceback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from app.config import load_config
    from app.resume import __main__ as cli

    (tmp_path / "config.yaml").write_text("resume_pth: x.yaml\n")
    monkeypatch.setattr(cli, "load_config", lambda: load_config(tmp_path))
    assert main(["check"]) == EXIT_INVALID
    assert "resume_pth" in capsys.readouterr().err
