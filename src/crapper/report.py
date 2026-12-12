from __future__ import annotations

import json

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
    preexisting_threshold: float | None = None,
) -> list[str]:
    header = (
        f"{'Function':<{name_width}} {'Namespace':<{namespace_width}} "
        f"{'CC':>4} {'Cov%':>7} {'CRAP':>8}"
    )
    lines = [header, "-" * len(header)]
    for entry in entries:
        marker = ""
        if (
            preexisting_threshold is not None
            and entry.crap is not None
            and entry.crap > preexisting_threshold
        ):
            marker = f"  [preexisting > {preexisting_threshold:.1f}]"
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
    preexisting_count: int = 0,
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
                preexisting_threshold=threshold,
            )
        )
        if threshold is not None and preexisting_count:
            lines.extend(
                [
                    "",
                    f"Preexisting violations above threshold {threshold:.1f}: "
                    f"{preexisting_count} (not failing threshold)",
                ]
            )
    lines.append("")
    return "\n".join(lines)


def _entry_dict(entry: Entry) -> dict:
    return {
        "path": entry.path,
        "language": entry.language,
        "namespace": entry.namespace,
        "name": entry.name,
        "start_line": entry.start_line,
        "end_line": entry.end_line,
        "complexity": entry.complexity,
        "coverage": entry.coverage,
        "crap": entry.crap,
        "changed": entry.changed,
    }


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
        "entries": [_entry_dict(entry) for entry in entries],
    }
    return json.dumps(payload, indent=2, ensure_ascii=False) + "\n"
