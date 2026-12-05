"""Readable explanations of a score (FR-11)."""

from app.scoring.types import Explanation, ScoreResult


def _pct(value: float | None) -> str:
    return "n/a" if value is None else f"{round(value * 100)}%"


def summarize(total: int, components: dict[str, float | None], explanation: Explanation) -> str:
    e = explanation
    lines = []
    if not e.weights_used:
        return "Score 0: no skills or requirements could be read from this listing."
    required = len(e.matched_required) + len(e.missing_required)
    if required:
        lines.append(
            f"You show {len(e.matched_required)} of {required} required skills "
            f"({', '.join(e.matched_required) or 'none'})."
        )
    if e.missing_required:
        lines.append(f"Missing required: {', '.join(e.missing_required)}.")
    nice = len(e.matched_nice) + len(e.missing_nice)
    if nice:
        lines.append(f"Nice-to-have: {len(e.matched_nice)} of {nice}.")
    judged = [c for c in e.checks if c.status not in ("n/a", "unknown")]
    if judged:
        lines.append("Requirements: " + ", ".join(f"{c.name} {c.status}" for c in judged) + ".")
    unknown = [c.name for c in e.checks if c.status == "unknown"]
    if unknown:
        lines.append(f"Couldn't judge: {', '.join(unknown)}.")
    parts = ", ".join(f"{name} {_pct(components[name])}" for name in e.weights_used)
    if e.caps:
        why = "; ".join(e.caps)
        lines.append(f"Score {e.uncapped_total} from {parts}, capped at {total}: {why}.")
    else:
        lines.append(f"Score {total} from {parts}.")
    return " ".join(lines)


def format_explanation(result: ScoreResult) -> str:
    """The stored explanation laid out for the terminal."""
    e = result.explanation
    out = [f"Score {result.total}  Priority {result.priority.value.title()}", "", e.summary, ""]
    out.append(
        "Components (0-100): "
        + ", ".join(
            f"{name} {_pct(value)}"
            for name, value in (
                ("semantic", result.semantic),
                ("keyword", result.keyword),
                ("requirements", result.requirements),
            )
        )
    )
    for check in e.checks:
        out.append(f"  {check.name:<18} {check.status:<8} {check.detail}")
    if e.missing_nice:
        out.append(f"Missing nice-to-have: {', '.join(e.missing_nice)}")
    return "\n".join(out)
