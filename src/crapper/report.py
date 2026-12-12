from __future__ import annotations

import json
from dataclasses import asdict

from crapper.model import Entry


def _format_coverage(coverage: float | None) -> str:
    if coverage is None:
        return "  N/A "
    return f"{coverage:5.1f}%"


def _format_crap(score: float | None) -> str:
    if score is None:
        return "     N/A"
    return f"{score:8.1f}"


def _table_lines(
    entries: list[Entry],
    *,
    name_width: int,
    namespace_width: int,
    mark_above: float | None = None,
) -> list[str]:
    header = (
        f"{'Function':<{name_width}} {'Namespace':<{namespace_width}} "
        f"{'CC':>4} {'Cov%':>7} {'CRAP':>8}"
    )
    lines = [header, "-" * len(header)]
    for entry in entries:
        marker = ""
        if mark_above is not None and entry.crap is not None and entry.crap > mark_above:
            marker = f"  [above {mark_above:.1f}]"
        lines.append(
            f"{entry.name:<{name_width}} {entry.namespace:<{namespace_width}} "
            f"{entry.complexity:4d} {_format_coverage(entry.coverage)} "
            f"{_format_crap(entry.crap)}{marker}"
        )
    return lines


def _column_widths(entries: list[Entry]) -> tuple[int, int]:
    if not entries:
        return 30, 35
    return (
        max(30, min(48, max(len(entry.name) for entry in entries))),
        max(35, min(72, max(len(entry.namespace) for entry in entries))),
    )


def format_report(entries: list[Entry]) -> str:
    name_width, namespace_width = _column_widths(entries)
    languages = ", ".join(sorted({entry.language for entry in entries}))
    lines = ["CRAP Report", "==========="]
    if languages:
        lines.append(f"Languages: {languages}")
        lines.append("")
    lines.extend(_table_lines(entries, name_width=name_width, namespace_width=namespace_width))
    lines.append("")
    return "\n".join(lines)


def format_changed_report(
    entries: list[Entry],
    base_ref: str,
    threshold: float | None = None,
) -> str:
    """Text report for `--changed-since`, separating changed and unchanged functions."""

    changed = [entry for entry in entries if entry.changed is True]
    unchanged = [entry for entry in entries if entry.changed is False]
    name_width, namespace_width = _column_widths(entries)
    title = f"CRAP Report (changed since {base_ref})"
    lines = [title, "=" * len(title)]
    languages = ", ".join(sorted({entry.language for entry in entries}))
    if languages:
        lines.append(f"Languages: {languages}")
    lines.extend(["", f"Changed functions ({len(changed)})"])
    if changed:
        lines.extend(_table_lines(changed, name_width=name_width, namespace_width=namespace_width))
    else:
        lines.append("(none)")

    if unchanged:
        lines.extend(["", f"Unchanged functions in changed files ({len(unchanged)})"])
        lines.extend(
            _table_lines(
                unchanged,
                name_width=name_width,
                namespace_width=namespace_width,
                mark_above=threshold,
            )
        )
        if threshold is not None:
            count = sum(e.crap is not None and e.crap > threshold for e in unchanged)
            if count:
                lines.append(f"\nUnchanged functions above threshold {threshold:.1f}: {count} (excluded)")
    lines.append("")
    return "\n".join(lines)


def format_json_report(
    entries: list[Entry],
    *,
    threshold: float | None = None,
    threshold_exceeded: bool = False,
    base: str | None = None,
    base_commit: str | None = None,
    head_commit: str | None = None,
) -> str:
    """Machine-readable JSON report for all modes, including empty and threshold-exceeded runs."""

    payload = {
        "base": base,
        "base_commit": base_commit,
        "head_commit": head_commit,
        "threshold": threshold,
        "threshold_exceeded": threshold_exceeded,
        "entries": [asdict(entry) for entry in entries],
    }
    return json.dumps(payload, indent=2, ensure_ascii=False) + "\n"
