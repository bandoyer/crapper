"""Load Cloverage, LCOV, JaCoCo, and Go coverage profiles.

Clojure prefers Cloverage's per-line form counts, then LCOV. Java uses JaCoCo
instruction counters. Go uses statement profiles. An LCOV report is named
`lcov.info`, or `coverage.<number>.info` as coverlet.MTP writes it for C#.
LCOV scores a function by its BRDA branch records when it has any, and by
line hits otherwise. LCOV records for the same file, in one report or
several, combine into one.
`percent_for` returns None when the file is absent; analysis turns that into 0%.

`load_bundle(root, reports)` reads only the given reports, as a default run
does with the ones its collectors wrote, and resolves a relative `SF:` path
against the module that wrote the report. `load_bundle(root)` reads every
report in the usual places; for an LCOV report inside crapper's own
`target/coverage/<language>/<module folder>/` layout, it resolves a relative
`SF:` path against `<root>/<module folder>` when that source file exists there
(as `<path>` or `src/<path>`), or falls back to `root` when `<module folder>`
is non-empty and the file exists under `root`, and leaves `SF:` as written
otherwise.
"""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from pathlib import Path
from typing import NamedTuple
from urllib.parse import unquote

from crapper.model import Function

_SPAN = re.compile(
    r'<span[^>]*title="(\d+) out of (\d+) forms covered"[^>]*>\s*(\d+)&nbsp;'
)
_LCOV_DA = re.compile(r"DA:(\d+),(\d+)")
_LCOV_BRDA = re.compile(r"BRDA:(\d+),([^,]*),([^,]*),(-|\d+)")
_DOCTYPE = re.compile(r"<!DOCTYPE[^>]*>", re.IGNORECASE)
_LCOV_SF = re.compile(r"^(\s*SF:)(.*?)\s*$", re.MULTILINE)
_LCOV_NAME = r"lcov\.info|coverage\.\d+\.info"
LCOV_LANGUAGES = frozenset({"typescript", "python", "rust", "csharp"})


class FileCoverage(dict):
    """Line hits for one file, plus branch hits keyed by line.

    The mapping itself is `line → (covered, total)` from `DA` records, so
    existing callers can keep indexing it. `branches` counts the distinct
    `BRDA` branches on each line, `(taken, total)`.

    Every record for the file adds to the same object: a line is hit when any
    record hits it, and a branch, identified by `(line, block, branch)`, is
    taken when any record took it.
    """

    def __init__(self):
        super().__init__()
        self.branches: dict[int, tuple[int, int]] = {}
        self._arms: dict[int, dict[tuple[str, str], bool]] = {}

    def add_line(self, line: int, hit: bool) -> None:
        covered = self.get(line, (0,))[0]
        self[line] = (max(covered, int(hit)), 1)

    def add_branch(self, line: int, block: str, branch: str, taken: bool) -> None:
        arms = self._arms.setdefault(line, {})
        arms[(block, branch)] = arms.get((block, branch), False) or taken
        self.branches[line] = (sum(arms.values()), len(arms))

    def merge(self, other: dict[int, tuple[int, int]]) -> None:
        for line, (covered, _total) in other.items():
            self.add_line(line, covered > 0)
        for line, arms in getattr(other, "_arms", {}).items():
            for (block, branch), taken in arms.items():
                self.add_branch(line, block, branch, taken)


def normalize_path(path: str) -> str:
    text = unquote(path).replace("\\", "/")
    if text.startswith("file:"):
        text = text[5:]
    while text.startswith("./"):
        text = text[2:]
    while "//" in text:
        text = text.replace("//", "/")
    return text


def _segments(path: str) -> list[str]:
    return [part for part in normalize_path(path).split("/") if part]


def suffix_match(path: str, suffix: str) -> bool:
    path_parts = _segments(path)
    suffix_parts = _segments(suffix)
    if not suffix_parts or len(suffix_parts) > len(path_parts):
        return False
    return path_parts[-len(suffix_parts) :] == suffix_parts


def _key_items(keys: list[str]) -> list[tuple[str, str]]:
    return [(key, normalize_path(key)) for key in keys]


def _exact_keys(items: list[tuple[str, str]], candidates: list[str]) -> list[str]:
    found: list[str] = []
    for candidate in candidates:
        for original, norm in items:
            if norm == candidate and original not in found:
                found.append(original)
    return found


def _nonempty_parts(candidates: list[str]) -> list[tuple[str, list[str]]]:
    found = []
    for candidate in candidates:
        parts = _segments(candidate)
        if parts:
            found.append((candidate, parts))
    return found


def _key_has_suffix(key_parts: list[str], parts: list[str]) -> bool:
    if len(key_parts) < len(parts):
        return False
    return key_parts[-len(parts) :] == parts


def _forward_matches(
    items: list[tuple[str, str]],
    parts_of: list[tuple[str, list[str]]],
    source_parts: list[tuple[str, ...]],
) -> list[str]:
    forward: list[tuple[int, str]] = []
    for _candidate, parts in parts_of:
        for original, norm in items:
            key_parts = _segments(norm)
            if not _key_has_suffix(key_parts, parts):
                continue
            if _longer_source_owns(key_parts, len(parts), source_parts):
                continue
            forward.append((len(key_parts) - len(parts), original))
    if not forward:
        return []
    smallest = min(extra for extra, _key in forward)
    return list(dict.fromkeys(key for extra, key in forward if extra == smallest))


def _key_is_proper_suffix(parts: list[str], key_parts: list[str]) -> bool:
    if not key_parts or len(key_parts) >= len(parts):
        return False
    return parts[-len(key_parts) :] == key_parts


def _reverse_key(
    items: list[tuple[str, str]],
    parts_of: list[tuple[str, list[str]]],
    source_parts: list[tuple[str, ...]],
    exclude_own: bool = True,
) -> str | None:
    own = {tuple(parts) for _candidate, parts in parts_of} if exclude_own else set()
    reverse: list[str] = []
    for _candidate, parts in parts_of:
        for original, norm in items:
            key_parts = _segments(norm)
            if not _key_is_proper_suffix(parts, key_parts):
                continue
            if _another_source_ends_with(key_parts, source_parts, own):
                continue
            reverse.append(original)
    unique = list(dict.fromkeys(reverse))
    if len(unique) == 1:
        return unique[0]
    return None


def _fallback_key(
    items: list[tuple[str, str]],
    parts_of: list[tuple[str, list[str]]],
    source_parts: list[tuple[str, ...]],
) -> str | None:
    forward = _forward_matches(items, parts_of, source_parts)
    if len(forward) == 1:
        return forward[0]
    if forward:
        return None
    return _reverse_key(items, parts_of, source_parts)


def _select_key(
    keys: list[str],
    source_path: str,
    source_parts: list[tuple[str, ...]],
    root: Path | None,
) -> str | None:
    """Report key for one source file, whose path is relative to `root`.

    An exact path wins, relative or absolute under `root`. A report path may be the source path plus a prefix
    (`proj/src/a.go` for `src/a.go`). It is not a match when another source
    file is a longer suffix of that key, so `b/main.go` does not take
    `a/b/main.go`.
    """

    items = _key_items(keys)
    candidates = _candidates(source_path, root)
    exact = _exact_keys(items, candidates)
    if exact:
        return exact[0]
    return _fallback_key(items, _nonempty_parts(candidates), source_parts)


def _is_root_file(root: Path | None, key: str) -> bool:
    if root is None:
        return False
    norm = normalize_path(key)
    return bool(norm) and not Path(norm).is_absolute() and (root / norm).is_file()


def _select_lcov_keys(
    keys: list[str],
    source_path: str,
    source_parts: list[tuple[str, ...]],
    root: Path | None,
    other_source_parts: list[tuple[str, ...]] | None = None,
) -> list[str]:
    """All unambiguous LCOV keys for one source file (direct matches plus any unique reverse suffix)."""

    items = _key_items(keys)
    direct, stripped = _candidate_groups(source_path, root)
    exact = _exact_keys(items, direct)
    if exact:
        if source_parts:
            remaining = [(original, norm) for original, norm in items if original not in exact]
            reverse = _reverse_key(
                remaining,
                _nonempty_parts(direct),
                source_parts if other_source_parts is None else other_source_parts,
                exclude_own=other_source_parts is None,
            )
            if reverse is not None and not _is_root_file(root, reverse):
                exact.append(reverse)
        return exact
    exact = _exact_keys(items, stripped)
    if exact:
        return exact
    found = _fallback_key(items, _nonempty_parts(direct + stripped), source_parts)
    return [found] if found is not None else []


def _longer_source_owns(
    key_parts: list[str], source_len: int, source_parts: list[tuple[str, ...]]
) -> bool:
    for other in source_parts:
        if len(other) <= source_len:
            continue
        if len(other) <= len(key_parts) and key_parts[-len(other) :] == list(other):
            return True
    return False


def _another_source_ends_with(
    key_parts: list[str],
    source_parts: list[tuple[str, ...]],
    own: set[tuple[str, ...]],
) -> bool:
    for other in source_parts:
        if other in own or len(other) < len(key_parts):
            continue
        if list(other[-len(key_parts) :]) == key_parts:
            return True
    return False


def _candidate_groups(source_path: str, root: Path | None) -> tuple[list[str], list[str]]:
    """Direct candidates (`relative`, `absolute`) and `src/`-stripped fallback candidates.

    With no root there is no absolute candidate: the current folder is never one.
    """

    relative = normalize_path(source_path)
    absolute = normalize_path((root / source_path).resolve().as_posix()) if source_path and root else ""
    direct = list(dict.fromkeys(value for value in (relative, absolute) if value))
    no_src = re.sub(r"^src/", "", relative)
    rel_no_src = re.sub(r"(^|/)src/", r"\1", relative)
    absolute_no_src = (
        normalize_path((root / rel_no_src).resolve().as_posix())
        if root and rel_no_src and rel_no_src != relative
        else ""
    )
    stripped = list(
        dict.fromkeys(value for value in (no_src, absolute_no_src) if value and value not in direct)
    )
    return direct, stripped


def _candidates(source_path: str, root: Path | None) -> list[str]:
    """Paths a report may use for the source: as given, absolute under `root`, and without `src/`."""

    direct, stripped = _candidate_groups(source_path, root)
    return direct + stripped


def coverage_percent(covered: int, total: int) -> float:
    if total <= 0:
        return 0.0
    return 100.0 * covered / total


def percent_for_range(lines: dict[int, tuple[int, int]] | None, start: int, end: int) -> float | None:
    if lines is None:
        return None
    covered = 0
    total = 0
    for line in range(start, end + 1):
        entry = lines.get(line)
        if entry is None:
            continue
        covered += entry[0]
        total += entry[1]
    if total == 0:
        return 0.0
    return coverage_percent(covered, total)


def parse_form_coverage(html: str) -> dict[int, tuple[int, int]]:
    found: dict[int, tuple[int, int]] = {}
    for covered, total, line in _SPAN.findall(html):
        total_forms = int(total)
        if total_forms <= 0:
            continue
        found[int(line)] = (int(covered), total_forms)
    return found


def _branch_hit(taken: str) -> bool:
    if taken == "-":
        return False
    try:
        return int(taken) > 0
    except ValueError:
        return False


def _read_lcov_line(current: FileCoverage, line: str) -> None:
    match = _LCOV_DA.match(line)
    if match:
        current.add_line(int(match.group(1)), int(match.group(2)) > 0)
        return
    branch = _LCOV_BRDA.match(line)
    if branch:
        current.add_branch(
            int(branch.group(1)), branch.group(2), branch.group(3), _branch_hit(branch.group(4))
        )


def parse_lcov(text: str) -> dict[str, FileCoverage]:
    """Coverage per `SF:` path. A path's repeated records combine (see FileCoverage)."""

    out: dict[str, FileCoverage] = {}
    current = None
    for raw in text.splitlines():
        line = raw.strip()
        if line.startswith("SF:"):
            current = out.setdefault(line[3:], FileCoverage())
        elif line == "end_of_record":
            current = None
        elif current is not None:
            _read_lcov_line(current, line)
    return out


def branch_percent(record, start: int, end: int) -> float | None:
    """Branch coverage for a function, or None when that span has no branches."""

    branches = getattr(record, "branches", None)
    if not branches:
        return None
    covered = 0
    total = 0
    for line in range(start, end + 1):
        entry = branches.get(line)
        if entry is None:
            continue
        covered += entry[0]
        total += entry[1]
    if total == 0:
        return None
    return coverage_percent(covered, total)


def parse_go_profile(text: str) -> dict[str, list[tuple[int, int, int, int]]]:
    """Map file → (start_line, end_line, statements, hits)."""

    out: dict[str, list[tuple[int, int, int, int]]] = {}
    for line_number, raw in enumerate(text.splitlines(), start=1):
        line = raw.strip()
        if not line or line.startswith("mode:"):
            continue
        fields = line.split()
        if len(fields) != 3 or ":" not in fields[0]:
            raise ValueError(f"invalid coverage segment on line {line_number}: {raw!r}")
        file_part, range_part = fields[0].split(":", 1)
        start_text, end_text = range_part.split(",", 1)
        start_line = int(start_text.split(".", 1)[0])
        end_line = int(end_text.split(".", 1)[0])
        statements = int(fields[1])
        hits = int(fields[2])
        out.setdefault(file_part, []).append((start_line, end_line, statements, hits))
    return out


def _profile_segments(profile, path: str, source_parts: list[tuple[str, ...]] | None, root: Path | None):
    if profile is None:
        return None
    key = _select_key(list(profile), path, source_parts or [], root)
    if key is None:
        return None
    return profile[key]


def go_percent(
    profile: dict[str, list[tuple[int, int, int, int]]] | None,
    path: str,
    start: int,
    end: int,
    source_parts: list[tuple[str, ...]] | None = None,
    root: Path | None = None,
) -> float | None:
    segments = _profile_segments(profile, path, source_parts, root)
    if segments is None:
        return None
    total = 0
    covered = 0
    for seg_start, seg_end, statements, hits in segments:
        if seg_end < start or seg_start > end:
            continue
        total += statements
        if hits > 0:
            covered += statements
    if total == 0:
        return 0.0
    return coverage_percent(covered, total)


@dataclass
class JacocoMethod:
    missed: int
    covered: int
    line: int

    @property
    def percent(self) -> float:
        return coverage_percent(self.covered, self.missed + self.covered)


def _jacoco_from_index(classes, class_names, method_name, line) -> float | None:
    pool: list[JacocoMethod] = []
    for name in class_names:
        for method in classes.get(f"{name}#{method_name}", []):
            pool.append(method)
    if not pool:
        return None
    for method in pool:
        if method.line == line:
            return method.percent
    nearest = min(pool, key=lambda method: abs(method.line - line))
    return nearest.percent


def _instruction_counter(method):
    for child in list(method):
        if child.tag == "counter" and child.get("type") == "INSTRUCTION":
            return child
    return None


def _method_line(method) -> int:
    try:
        return int(method.get("line") or "0")
    except ValueError:
        return 0


def _record_jacoco_method(found: dict[str, list[JacocoMethod]], class_name: str, method) -> None:
    if method.tag != "method":
        return
    counter = _instruction_counter(method)
    if counter is None:
        return
    key = f"{class_name}#{method.get('name', '')}"
    found.setdefault(key, []).append(
        JacocoMethod(
            missed=int(counter.get("missed") or "0"),
            covered=int(counter.get("covered") or "0"),
            line=_method_line(method),
        )
    )


def parse_jacoco_index(text: str) -> dict[str, list[JacocoMethod]]:
    """Key methods as `binary.class.name#method`."""

    cleaned = _DOCTYPE.sub("", text)
    root = ET.fromstring(cleaned)
    found: dict[str, list[JacocoMethod]] = {}
    for class_node in root.iter("class"):
        class_name = class_node.get("name", "").replace("/", ".")
        for method in list(class_node):
            _record_jacoco_method(found, class_name, method)
    return found


@dataclass
class CoverageBundle:
    lcov: dict[str, dict[int, tuple[int, int]]] = field(default_factory=dict)
    go_profile: dict[str, list[tuple[int, int, int, int]]] | None = None
    jacoco: dict[str, list[JacocoMethod]] | None = None
    form_html: dict[str, dict[int, tuple[int, int]]] = field(default_factory=dict)
    source_parts: list[tuple[str, ...]] = field(default_factory=list)
    _source_parts_by_path: dict[str, list[tuple[str, ...]]] = field(default_factory=dict)
    root: Path | None = None

    def has_data(self) -> bool:
        """A file name alone does not give a run any coverage measurements."""
        return bool(
            self.go_profile or self.jacoco or any(self.form_html.values())
            or any(record or getattr(record, "branches", None) for record in self.lcov.values())
        )

    def bind_sources(self, paths: list[str], root: Path | None = None) -> None:
        """Remember project files, relative to `root`, so a short path cannot take a longer file's report."""

        self.root = root
        found: list[tuple[str, ...]] = []
        seen: set[tuple[str, ...]] = set()
        by_path: dict[str, list[tuple[str, ...]]] = {}
        for source in paths:
            entry = by_path.setdefault(normalize_path(source), [])
            for candidate in _candidates(source, root):
                parts = tuple(_segments(candidate))
                if not parts:
                    continue
                if parts not in entry:
                    entry.append(parts)
                if parts not in seen:
                    seen.add(parts)
                    found.append(parts)
        self.source_parts = found
        self._source_parts_by_path = by_path

    def percent_for(self, function: Function) -> float | None:
        if function.language == "java":
            names = []
            if function.jacoco_class:
                names.append(function.jacoco_class)
            if function.namespace not in names:
                names.append(function.namespace)
            return _jacoco_from_index(
                self.jacoco or {}, names, function.name, function.start_line
            )
        if function.language == "go":
            return go_percent(
                self.go_profile,
                function.path,
                function.start_line,
                function.end_line,
                self.source_parts,
                self.root,
            )
        html = self._html_lines(function.path)
        if html is not None:
            return percent_for_range(html, function.start_line, function.end_line)
        record = self._lcov_lines(function.path)
        if record is None:
            return None
        branched = branch_percent(record, function.start_line, function.end_line)
        if branched is not None:
            return branched
        return percent_for_range(record, function.start_line, function.end_line)

    def _html_lines(self, path: str) -> dict[int, tuple[int, int]] | None:
        return _lookup(self.form_html, path, self.source_parts, self.root)

    def _other_source_parts(self, path: str) -> list[tuple[str, ...]]:
        norm = normalize_path(path)
        return [
            parts
            for source, entries in self._source_parts_by_path.items()
            if source != norm
            for parts in entries
        ]

    def _lcov_lines(self, path: str) -> dict[int, tuple[int, int]] | None:
        if not self.lcov:
            return None
        other_parts = self._other_source_parts(path) if self._source_parts_by_path else None
        keys = _select_lcov_keys(list(self.lcov), path, self.source_parts, self.root, other_parts)
        if not keys:
            return None
        if len(keys) == 1:
            return self.lcov[keys[0]]
        combined = FileCoverage()
        for key in keys:
            combined.merge(self.lcov[key])
        return combined


def _lookup(
    index: dict[str, dict],
    source_path: str,
    source_parts: list[tuple[str, ...]],
    root: Path | None,
):
    if not index:
        return None
    key = _select_key(list(index), source_path, source_parts, root)
    if key is None:
        return None
    return index[key]


def _read(path: Path) -> str | None:
    if not path.is_file():
        return None
    return path.read_text(encoding="utf-8", errors="replace")


class Report(NamedTuple):
    """A coverage report, the module folder its relative `SF:` paths start from, and its run's status.

    `module` is None when a report's origin is unknown (reports outside
    `target/coverage/<language>/`), so its paths stay as written. `code` is
    the exit status of the coverage run that wrote the report: 0 when the run
    succeeded, and for a report found on disk. A failed run can still write a
    report, such as a Go profile or an LCOV file from tests that failed under
    coverage, so a non-zero `code` marks coverage that may be missing lines
    the failed run never reached.
    """

    path: Path
    module: Path | None = None
    code: int = 0


def _module_from_layout(root: Path, path: Path) -> Path | None:
    """Candidate module folder inferred from `target/coverage/<language>/<module>/<lcov>`."""

    try:
        parts = path.relative_to(root).parts
    except ValueError:
        return None
    if (
        len(parts) < 4
        or parts[0] != "target"
        or parts[1] != "coverage"
        or parts[2] not in LCOV_LANGUAGES
        or not re.fullmatch(_LCOV_NAME, parts[-1])
    ):
        return None
    return root.resolve().joinpath(*parts[3:-1])


def _existing_source(folder: Path, relative: str) -> Path | None:
    if not folder.is_dir():
        return None
    for candidate in (folder / relative, folder / "src" / relative):
        if candidate.is_file():
            return candidate.resolve()
    return None


def _reports_on_disk(root: Path) -> list[Report]:
    paths = list(root.glob("target/coverage/**/lcov.info"))
    paths.extend(root.glob("target/coverage/**/coverage.*.info"))
    paths.extend(root.glob("coverage/**/lcov.info"))
    paths.extend(
        [
            root / "target" / "coverage" / "coverage.out",
            root / "target" / "coverage" / "go" / "coverage.out",
            root / "coverage.out",
        ]
    )
    paths.extend(root.glob("*/target/coverage/go/coverage.out"))
    paths.extend(root.glob("*/*/target/coverage/go/coverage.out"))
    paths.append(root / "target" / "site" / "jacoco" / "jacoco.xml")
    paths.extend(root.glob("*/target/site/jacoco/jacoco.xml"))
    paths.extend(root.glob("*/*/target/site/jacoco/jacoco.xml"))
    return [Report(path, _module_from_layout(root, path)) for path in paths]


def report_versions(root: Path) -> set[tuple[Path, int]]:
    """Identify reports a custom command leaves untouched, without deleting user files."""
    paths = [report.path for report in _reports_on_disk(root)]
    paths.extend(root.glob("target/coverage/**/*.html"))
    return {(path, path.stat().st_mtime_ns) for path in paths if path.is_file()}


def _resolve_sources(text: str, module: Path, fallback: Path | None = None) -> str:
    """Rewrite each relative `SF:` path under `module`.

    When `fallback` is given (on-disk reports), only rewrite when the source
    file exists under `module` (as `<path>` or `src/<path>`), or under
    `fallback` when `module != fallback`; otherwise leave `SF:` as written.
    """

    def resolve(match: re.Match) -> str:
        path = normalize_path(match.group(2))
        if Path(path).is_absolute():
            return match.group(0)
        if fallback is None:
            return match.group(1) + (module / path).resolve().as_posix()
        found = _existing_source(module, path)
        if found is None and module != fallback:
            found = _existing_source(fallback, path)
        return match.group(0) if found is None else match.group(1) + found.as_posix()

    return _LCOV_SF.sub(resolve, text)


def _report_texts(reports: list[Report], name: str) -> list[tuple[Report, str]]:
    """Each report file whose name matches the pattern `name`, once per file, with its text."""

    texts: list[tuple[Report, str]] = []
    seen: set[Path] = set()
    for report in reports:
        resolved = report.path.resolve()
        if not re.fullmatch(name, report.path.name) or resolved in seen:
            continue
        seen.add(resolved)
        text = _read(report.path)
        if text:
            texts.append((report, text))
    return texts


def _merge_lcov(reports: list[Report], fallback: Path | None = None) -> dict[str, FileCoverage]:
    """Every report read as one, so a file named in two reports combines like a repeated record."""

    texts = [
        text if report.module is None else _resolve_sources(text, report.module, fallback)
        for report, text in _report_texts(reports, _LCOV_NAME)
    ]
    return parse_lcov("\n".join(texts))


def _merge_go(reports: list[Report]) -> dict[str, list[tuple[int, int, int, int]]]:
    merged: dict[str, list[tuple[int, int, int, int]]] = {}
    for _report, text in _report_texts(reports, r"coverage\.out"):
        for key, segments in parse_go_profile(text).items():
            merged.setdefault(key, []).extend(segments)
    return merged


def _merge_jacoco(reports: list[Report]) -> dict[str, list[JacocoMethod]]:
    merged: dict[str, list[JacocoMethod]] = {}
    for _report, text in _report_texts(reports, r"jacoco\.xml"):
        for key, methods in parse_jacoco_index(text).items():
            merged.setdefault(key, []).extend(methods)
    return merged


def _merge_forms(root: Path, skip: set[Path]) -> dict[str, dict[int, tuple[int, int]]]:
    coverage_dir = root / "target" / "coverage"
    found: dict[str, dict[int, tuple[int, int]]] = {}
    if not coverage_dir.is_dir():
        return found
    for html_path in coverage_dir.rglob("*.html"):
        if html_path in skip:
            continue
        text = _read(html_path)
        if not text or "forms covered" not in text:
            continue
        relative = html_path.relative_to(coverage_dir).as_posix()
        relative = relative[: -len(".html")]
        found[relative] = parse_form_coverage(text)
    return found


def load_bundle(
    root: Path,
    reports: list[Report] | None = None,
    *,
    previous: set[tuple[Path, int]] | None = None,
) -> CoverageBundle:
    """Coverage from `reports`, or from every report on disk when it is None."""

    on_disk = reports is None
    if reports is None:
        reports = _reports_on_disk(root)
    skip = {path for path, _ in previous & report_versions(root)} if previous else set()
    if skip:
        reports = [report for report in reports if report.path not in skip]
    go_profile = _merge_go(reports)
    jacoco = _merge_jacoco(reports)
    return CoverageBundle(
        lcov=_merge_lcov(reports, root.resolve() if on_disk else None),
        go_profile=go_profile or None,
        jacoco=jacoco or None,
        form_html=_merge_forms(root, skip),
    )
