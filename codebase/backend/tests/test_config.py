from pathlib import Path

import pytest
import yaml

from app.config import (
    REPO_ROOT,
    CompanyBoards,
    ConfigError,
    KeywordGroups,
    load_companies,
    load_config,
    load_keyword_groups,
)


def test_defaults_when_no_config_file(tmp_path: Path) -> None:
    config = load_config(tmp_path)
    assert config.resume_path == tmp_path / "data/private/master_resume.yaml"
    assert config.database_path == tmp_path / "data/private/auto_job.db"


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


def test_search_defaults(tmp_path: Path) -> None:
    search = load_config(tmp_path).search
    assert search.locations == []
    assert search.remote == "include"
    assert search.max_age_days == 30
    assert search.exclude_keywords == []


def test_search_settings_are_read(tmp_path: Path) -> None:
    (tmp_path / "config.yaml").write_text(
        "search:\n  locations: [Boston]\n  remote: only\n  max_age_days: null\n"
    )
    search = load_config(tmp_path).search
    assert search.locations == ["Boston"]
    assert search.remote == "only"
    assert search.max_age_days is None


def test_unknown_nested_key_is_rejected(tmp_path: Path) -> None:
    (tmp_path / "config.yaml").write_text("search:\n  remote_only: true\n")
    with pytest.raises(ConfigError, match=r"search\.remote_only"):
        load_config(tmp_path)


def test_bad_remote_value_is_rejected(tmp_path: Path) -> None:
    (tmp_path / "config.yaml").write_text("search:\n  remote: sometimes\n")
    with pytest.raises(ConfigError, match=r"search\.remote"):
        load_config(tmp_path)


def test_unknown_ats_is_rejected(tmp_path: Path) -> None:
    (tmp_path / "config.yaml").write_text("companies:\n  workday: {acme: Acme}\n")
    with pytest.raises(ConfigError, match=r"companies\.workday"):
        load_config(tmp_path)


def write_companies(root: Path, text: str) -> None:
    (root / "data").mkdir()
    (root / "data/companies.yaml").write_text(text)


def test_companies_file_and_config_companies_are_merged(tmp_path: Path) -> None:
    write_companies(tmp_path, "greenhouse:\n  stripe: Stripe\nashby:\n  openai: OpenAI\n")
    (tmp_path / "config.yaml").write_text(
        "companies:\n  greenhouse:\n    acme: Acme\n  ashby:\n    openai: Open AI Inc\n"
    )
    companies = load_companies(load_config(tmp_path))
    assert companies.greenhouse == {"stripe": "Stripe", "acme": "Acme"}
    assert companies.ashby == {"openai": "Open AI Inc"}  # config.yaml wins
    assert companies.lever == {}
    assert companies.count() == 3


def test_companies_file_can_be_turned_off(tmp_path: Path) -> None:
    write_companies(tmp_path, "greenhouse:\n  stripe: Stripe\n")
    (tmp_path / "config.yaml").write_text("companies_file: null\n")
    assert load_companies(load_config(tmp_path)).count() == 0


def test_missing_companies_file_is_a_config_error(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match="doesn't exist"):
        load_companies(load_config(tmp_path))


def test_invalid_companies_file_names_the_file_and_field(tmp_path: Path) -> None:
    write_companies(tmp_path, "greenhouse:\n  stripe: [not, a, name]\n")
    with pytest.raises(ConfigError, match=r"companies\.yaml[\s\S]*greenhouse\.stripe"):
        load_companies(load_config(tmp_path))


def test_shipped_companies_file_is_valid() -> None:
    # Reads the committed starter list directly, so a personal config.yaml can't affect this.
    shipped = REPO_ROOT / "data/companies.yaml"
    companies = CompanyBoards.model_validate(yaml.safe_load(shipped.read_text()))
    assert companies.count() >= 5


@pytest.mark.parametrize("token", ["../x", "a/b", "a?b=1", "https://evil.com", "", "-x"])
def test_board_tokens_must_be_plain_names(tmp_path: Path, token: str) -> None:
    (tmp_path / "config.yaml").write_text(f'companies:\n  lever:\n    "{token}": X\n')
    with pytest.raises(ConfigError, match="plain name from the careers URL"):
        load_config(tmp_path)


def test_board_tokens_allow_dots_dashes_and_underscores(tmp_path: Path) -> None:
    (tmp_path / "config.yaml").write_text("companies:\n  lever:\n    acme-co.eu_2: Acme\n")
    assert load_config(tmp_path).companies.lever == {"acme-co.eu_2": "Acme"}


@pytest.mark.parametrize("ats", ["smartrecruiters", "workable"])
def test_new_boards_are_merged_and_checked(tmp_path: Path, ats: str) -> None:
    write_companies(tmp_path, f"{ats}:\n  ServiceNow: ServiceNow\n")
    (tmp_path / "config.yaml").write_text(f"companies:\n  {ats}:\n    acme: Acme\n")
    companies = load_companies(load_config(tmp_path))
    assert getattr(companies, ats) == {"ServiceNow": "ServiceNow", "acme": "Acme"}
    assert companies.count() == 2
    (tmp_path / "config.yaml").write_text(f'companies:\n  {ats}:\n    "../x": X\n')
    with pytest.raises(ConfigError, match="plain name from the careers URL"):
        load_config(tmp_path)


def test_smartrecruiters_detail_cap_defaults_and_is_bounded(tmp_path: Path) -> None:
    assert load_config(tmp_path).sources.smartrecruiters_max_details == 100
    (tmp_path / "config.yaml").write_text("sources:\n  smartrecruiters_max_details: 0\n")
    with pytest.raises(ConfigError, match="smartrecruiters_max_details"):
        load_config(tmp_path)


def write_groups(root: Path, text: str) -> None:
    (root / "data").mkdir(exist_ok=True)
    (root / "data/keyword_groups.yaml").write_text(text)


def test_keyword_groups_file_and_config_groups_are_combined(tmp_path: Path) -> None:
    write_groups(tmp_path, "- [software engineer, software developer]\n")
    (tmp_path / "config.yaml").write_text("keyword_groups:\n  - [rust, rustacean]\n")
    assert load_keyword_groups(load_config(tmp_path)) == [
        ["software engineer", "software developer"],
        ["rust", "rustacean"],
    ]


def test_keyword_groups_file_can_be_turned_off(tmp_path: Path) -> None:
    (tmp_path / "config.yaml").write_text("keyword_groups_file: null\n")
    assert load_keyword_groups(load_config(tmp_path)) == []


def test_missing_keyword_groups_file_is_a_config_error(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match="keyword_groups_file .* doesn't exist"):
        load_keyword_groups(load_config(tmp_path))


@pytest.mark.parametrize("group", ["[lonely]", "[a, '  ']"], ids=["one-term", "blank-term"])
def test_bad_keyword_group_in_config_is_rejected(tmp_path: Path, group: str) -> None:
    (tmp_path / "config.yaml").write_text(f"keyword_groups:\n  - {group}\n")
    with pytest.raises(ConfigError, match="at least two non-blank terms"):
        load_config(tmp_path)


def test_bad_keyword_group_in_file_names_the_file(tmp_path: Path) -> None:
    write_groups(tmp_path, "- [only-one]\n")
    with pytest.raises(ConfigError, match=r"keyword_groups\.yaml[\s\S]*two non-blank terms"):
        load_keyword_groups(load_config(tmp_path))


def test_shipped_keyword_groups_file_is_valid() -> None:
    shipped = REPO_ROOT / "data/keyword_groups.yaml"
    groups = KeywordGroups.model_validate({"groups": yaml.safe_load(shipped.read_text())})
    assert any("software developer" in group for group in groups.groups)


def test_job_types_are_read_and_checked(tmp_path: Path) -> None:
    (tmp_path / "config.yaml").write_text("search:\n  job_types: [full-time, internship]\n")
    assert load_config(tmp_path).search.job_types == ["full-time", "internship"]
    (tmp_path / "config.yaml").write_text("search:\n  job_types: [fulltime]\n")
    with pytest.raises(ConfigError, match=r"search\.job_types"):
        load_config(tmp_path)


def test_scoring_defaults_match_the_spec(tmp_path: Path) -> None:
    scoring = load_config(tmp_path).scoring
    assert (scoring.priority_thresholds.high, scoring.priority_thresholds.medium) == (65, 55)
    assert scoring.weights.semantic + scoring.weights.keyword + scoring.weights.requirements == (
        pytest.approx(1.0)
    )
    assert scoring.skills_file == tmp_path / "data/skills.yaml"


def test_scoring_settings_are_read(tmp_path: Path) -> None:
    (tmp_path / "config.yaml").write_text(
        "scoring:\n  weights: {keyword: 1, semantic: 0, requirements: 0}\n"
        "  priority_thresholds: {high: 80, medium: 40}\n"
    )
    scoring = load_config(tmp_path).scoring
    assert scoring.weights.keyword == 1
    assert scoring.priority_thresholds.high == 80


def test_thresholds_out_of_order_are_a_config_error(tmp_path: Path) -> None:
    (tmp_path / "config.yaml").write_text(
        "scoring:\n  priority_thresholds: {high: 40, medium: 60}\n"
    )
    with pytest.raises(ConfigError, match="above medium"):
        load_config(tmp_path)


def test_negative_weight_is_a_config_error(tmp_path: Path) -> None:
    (tmp_path / "config.yaml").write_text("scoring:\n  weights: {keyword: -1}\n")
    with pytest.raises(ConfigError, match="scoring.weights.keyword"):
        load_config(tmp_path)


def test_example_config_loads() -> None:
    from app.config import REPO_ROOT

    example = yaml.safe_load((REPO_ROOT / "config.example.yaml").read_text())
    from app.config import AppConfig

    assert AppConfig.model_validate(example).scoring.priority_thresholds.high == 65


def test_search_source_defaults_and_limits(tmp_path: Path) -> None:
    sources = load_config(tmp_path).sources
    assert (sources.search_overlap_days, sources.adzuna.country, sources.adzuna.daily_calls) == (
        2,
        "us",
        200,
    )
    assert (sources.jooble.daily_calls, sources.jooble.total_calls) == (5, 450)
    assert sources.muse.categories == [] and sources.muse.levels == []
    for bad, setting in [
        ("adzuna: {country: USA}", "country"),
        ("adzuna: {daily_calls: -1}", "daily_calls"),
        ("muse: {levels: [intern]}", "levels"),
        ("jooble: {surprise: 1}", "surprise"),
    ]:
        (tmp_path / "config.yaml").write_text(f"sources:\n  {bad}\n")
        with pytest.raises(ConfigError, match=setting):
            load_config(tmp_path)


def test_the_example_config_is_valid() -> None:
    from app.config import REPO_ROOT, AppConfig, _read_yaml

    AppConfig.model_validate(_read_yaml(REPO_ROOT / "config.example.yaml"))
