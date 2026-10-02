"""The skills dictionary and the matcher built from it.

Rule-based extraction: a curated list of skills, each with aliases ("JS" -> JavaScript), found in
text by whole-word matching. It's predictable and free, and its blind spot is any skill that isn't
in the list. Embeddings (Stage 4b) cover part of that gap.
"""

import re
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import yaml

from app.config import ConfigError


class Skill:
    def __init__(self, name: str, aliases: list[str], exact_case: list[str]) -> None:
        self.name = name
        # Part of the config version, so editing the dictionary re-scores old jobs.
        self.signature = "|".join([*sorted(aliases), "=", *sorted(exact_case)])
        # A one-letter name ("C", "R") is also a grade, an initial and a prefix ("C-level"), so
        # only its longer aliases ("c programming") count.
        names = [] if len(name) == 1 else [name.lower()]
        folded = {*names, *(alias.lower() for alias in aliases)} - {
            word.lower() for word in exact_case
        }
        self._folded = _compile(sorted(folded, key=len, reverse=True), re.IGNORECASE)
        self._exact = _compile(exact_case, 0)

    def found_in(self, text: str) -> bool:
        found = self._folded and self._folded.search(text)
        return bool(found or (self._exact and self._exact.search(text)))


def _compile(words: list[str], flags: int) -> re.Pattern[str] | None:
    if not words:
        return None
    # Lookarounds instead of \b so "C++", "C#" and ".NET" work. The "." in both guards keeps
    # "js" out of "Node.js" while still letting "Python." end a sentence.
    body = "|".join(re.escape(word) for word in words)
    # Not "Go to market", "Go ahead": a capitalised sentence start is still the English verb.
    verb = r"(?!\s+(?:to|ahead|live|through|beyond|above)\b)"
    return re.compile(rf"(?<![\w+#.])(?:{body})(?![\w+#]){verb}(?!\.\w)", flags)


class SkillMatcher:
    def __init__(self, skills: list[Skill]) -> None:
        self.skills = skills

    def find(self, text: str) -> list[str]:
        """Canonical names of every skill in `text`, in dictionary order."""
        return [skill.name for skill in self.skills if skill.found_in(text)]


def _parse_entry(name: str, value: Any) -> Skill:
    if value is None:
        return Skill(name, [], [])
    if isinstance(value, list):
        return Skill(name, [str(v) for v in value], [])
    if isinstance(value, dict) and set(value) <= {"aliases", "exact_case"}:
        return Skill(
            name,
            [str(v) for v in value.get("aliases") or []],
            [str(v) for v in value.get("exact_case") or []],
        )
    raise ConfigError(
        f"skills dictionary entry {name!r} should be a list of aliases or "
        "{aliases: [...], exact_case: [...]}"
    )


def build_matcher(entries: Mapping[str, Any]) -> SkillMatcher:
    return SkillMatcher([_parse_entry(str(name), value) for name, value in entries.items()])


def load_matcher(path: Path, extra: Mapping[str, list[str]]) -> SkillMatcher:
    """The shared dictionary at `path` plus the user's `extra_skills` (which win on a clash)."""
    if not path.is_file():
        raise ConfigError(
            f"skills file {path} doesn't exist.\n"
            "  fix: restore data/skills.yaml from git or point scoring.skills_file elsewhere."
        )
    try:
        shared = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except yaml.YAMLError as error:
        raise ConfigError(f"{path} isn't valid YAML: {error}") from None
    if not isinstance(shared, dict):
        raise ConfigError(f"{path} should map each skill name to its aliases")
    return build_matcher({**shared, **extra})
