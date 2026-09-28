from pathlib import Path

import pytest

from app.config import ConfigError, load_config


def test_defaults_when_no_config_file(tmp_path: Path) -> None:
    config = load_config(tmp_path)
    assert config.resume_path == tmp_path / "data/private/master_resume.yaml"


def test_relative_path_resolves_against_root(tmp_path: Path) -> None:
    (tmp_path / "config.yaml").write_text("resume_path: my/resume.yaml\n")
    assert load_config(tmp_path).resume_path == tmp_path / "my/resume.yaml"


def test_absolute_path_is_kept(tmp_path: Path) -> None:
    (tmp_path / "config.yaml").write_text("resume_path: /somewhere/resume.yaml\n")
    assert load_config(tmp_path).resume_path == Path("/somewhere/resume.yaml")


def test_unknown_config_key_is_rejected(tmp_path: Path) -> None:
    (tmp_path / "config.yaml").write_text("resume_pth: x.yaml\n")
    with pytest.raises(ConfigError, match="resume_pth") as caught:
        load_config(tmp_path)
    assert "allowed settings are resume_path" in str(caught.value)


def test_tilde_expands_to_home(tmp_path: Path) -> None:
    (tmp_path / "config.yaml").write_text("resume_path: ~/resume.yaml\n")
    assert load_config(tmp_path).resume_path == Path.home() / "resume.yaml"


def test_blank_resume_path_is_a_config_error(tmp_path: Path) -> None:
    (tmp_path / "config.yaml").write_text("resume_path:\n")
    with pytest.raises(ConfigError, match="resume_path"):
        load_config(tmp_path)


def test_invalid_yaml_is_a_config_error(tmp_path: Path) -> None:
    (tmp_path / "config.yaml").write_text("resume_path: [unclosed\n")
    with pytest.raises(ConfigError, match="isn't valid YAML"):
        load_config(tmp_path)
