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
    def __init__(
        self, name: str, aliases: list[str], exact_case: list[str], ambiguous: bool = False
    ) -> None:
        self.name = name
        # Part of the config version, so editing the dictionary re-scores old jobs.
        self.signature = "|".join(
            [*sorted(aliases), "=", *sorted(exact_case), *(["~"] if ambiguous else [])]
        )
        # A one-letter name ("C", "R") is also a grade, an initial and a prefix ("C-level"), so
        # only its longer aliases ("c programming") count.
        names = [] if len(name) == 1 else [name.lower()]
        folded = {*names, *(alias.lower() for alias in aliases)} - {
            word.lower() for word in exact_case
        }
        self._folded = _compile(
            sorted(folded, key=len, reverse=True), re.IGNORECASE, verb_guard=ambiguous
        )
        self._exact = _compile(exact_case, 0, verb_guard=True)

    def found_in(self, text: str) -> bool:
        found = self._folded and self._folded.search(text)
        return bool(found or (self._exact and self._exact.search(text)))

    def forms_in(self, text: str) -> list[str]:
        """The words `text` uses for this skill, as written there and in text order."""
        matches = [
            match
            for pattern in (self._folded, self._exact)
            if pattern
            for match in pattern.finditer(text)
        ]
        return [match.group(0) for match in sorted(matches, key=lambda m: m.start())]


def _compile(words: list[str], flags: int, verb_guard: bool = False) -> re.Pattern[str] | None:
    if not words:
        return None
    # Lookarounds instead of \b so "C++", "C#" and ".NET" work. The "." in both guards keeps
    # "js" out of "Node.js" while still letting "Python." end a sentence.
    body = "|".join(re.escape(word) for word in words)
    # Words that are also English ("Go", "react", "express"): not "Go to market", "react to
    # feedback", where they're verbs. Exact-case words always get this guard (a capitalised
    # sentence start is still the verb); other skills only when marked `ambiguous`, so "Python to
    # build services" still counts.
    verb = r"(?!\s+(?:to|ahead|live|through|beyond|above)\b)" if verb_guard else ""
    return re.compile(rf"(?<![\w+#.])(?:{body})(?![\w+#]){verb}(?!\.\w)", flags)


class SkillMatcher:
    def __init__(self, skills: list[Skill]) -> None:
        self.skills = skills
        self._by_name = {skill.name: skill for skill in skills}

    def find(self, text: str) -> list[str]:
        """Canonical names of every skill in `text`, in dictionary order."""
        return [skill.name for skill in self.skills if skill.found_in(text)]

    def skill(self, name: str) -> Skill:
        return self._by_name[name]


def _parse_entry(name: str, value: Any) -> Skill:
    if value is None:
        return Skill(name, [], [])
    if isinstance(value, list):
        return Skill(name, [str(v) for v in value], [])
    if isinstance(value, dict) and set(value) <= {"aliases", "exact_case", "ambiguous"}:
        return Skill(
            name,
            [str(v) for v in value.get("aliases") or []],
            [str(v) for v in value.get("exact_case") or []],
            ambiguous=value.get("ambiguous") is True,
        )
    raise ConfigError(
        f"skills dictionary entry {name!r} should be a list of aliases or "
        "{aliases: [...], exact_case: [...], ambiguous: true}"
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
