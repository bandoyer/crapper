"""Command line for the multi-language CRAP tool."""

from __future__ import annotations

import math
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path

from crapper.analyze import analyze_files
from crapper.changes import (
    ChangedSelection,
    DirtyWorktreeError,
    GitError,
    select_changed_since,
)
from crapper.coverage import CoverageBundle, load_bundle, report_versions
from crapper.discover import (
    CLOJURE_TEST_SUFFIXES,
    GO_TEST_SUFFIX,
    JS_TEST_SUFFIXES,
    SKIP_DIRS,
    TEST_DIRS,
    is_test_file,
    iter_source_files,
    language_of,
)
from crapper.metrics import write_metrics
from crapper.report import format_changed_report, format_json_report, format_report
from crapper.runners import collect_coverage, redirect_stdout_to_stderr, run_coverage

_SKIPPED_DIRS = ", ".join(sorted(SKIP_DIRS | TEST_DIRS))
_TEST_PATTERNS = ", ".join(
    [
        f"*{GO_TEST_SUFFIX}",
        *[f"*{suffix}" for suffix in CLOJURE_TEST_SUFFIXES],
        *[f"*{suffix}" for suffix in JS_TEST_SUFFIXES],
        "test_*.py",
        "*_test.py",
        "conftest.py",
    ]
)

HELP = f"""\
Usage: crapper [options] [path-or-filter ...]

Detect the language of each source file and score it with the CRAP metric
CRAP = CC² × (1 − coverage)³ + CC. Writes .metrics/crap.edn for uml-viewer
and prints a report sorted worst first.

Languages: Clojure (.clj .cljc .cljs .bb), Java (.java), Go (.go),
TypeScript and JavaScript (.ts .tsx .mts .cts .js .jsx .mjs .cjs),
Rust (.rs), Python (.py), C# (.cs).

Options:
  -h, --help                    Print this help and exit.
  --root <path>                 Project root. Metrics are written here.
                                Default: the current directory.
  -s, --source-root <path>      Walk this tree instead of the project root.
                                May be repeated.
  --changed                     Analyze added and modified source files from
                                git status.
  --changed-since <commit>      Analyze committed source changes between
                                <commit> and HEAD, and classify functions.
  --no-coverage                 Score complexity only. Coverage and CRAP are N/A.
  --use-existing-coverage       Read coverage already on disk. Do not rerun tests.
  --coverage-command <cmd>      Run this command instead of the per-language
                                coverage tools, then read the reports it wrote.
  --threshold <number>          Exit 2 when the worst CRAP score is above this
                                (changed functions only with --changed-since).
  --format <text|json>          Output format: text (default) or json.

Arguments:
  path              File or directory to analyze. Test paths are included when
                    you name them explicitly.
  filter            When the argument is not a path, only source files whose
                    path contains this text are analyzed.

With no paths, source files under the project root are analyzed. Directories
named {_SKIPPED_DIRS} are skipped, as are {_TEST_PATTERNS}.
A C# file is skipped in a test project (a folder name with a Test or Tests
part, or ending in Tests, or a .csproj that marks itself a test project), and
in its project's bin/ and obj/.

Coverage, when it is produced:
  Clojure      clj -M:cov --lcov, then Cloverage form counts or LCOV
  Java         Maven JaCoCo instruction coverage, for each pom.xml module
  Go           go test ./... -coverprofile=...
  TypeScript   npm run coverage, Vitest's own LCOV, or c8 around npm test
  Rust         cargo llvm-cov, or cargo tarpaulin, in the nearest Cargo.toml
  Python       coverage.py LCOV, via pytest or unittest, per project
  C#           dotnet test --coverlet --coverlet-output-format lcov, once in
               the project root; test projects need coverlet.MTP

uml-viewer joins .metrics/crap.edn on :namespace and :name.
  Clojure      the ns, and the defn name
  Java         package.Class, and the method name
  Go           import path, or import.path.Receiver for methods
  TypeScript   dotted module path, or module.Class for methods
  Rust         crate::module, or crate::module::Type for methods
  Python       dotted module path, or module.Class for methods
  C#           namespace.Class, and the method name (a constructor's is its class's)
"""


@dataclass
class Options:
    action: str
    message: str = ""
    exit_code: int = 0
    project_root: Path = field(default_factory=lambda: Path("."))
    source_roots: list[str] = field(default_factory=list)
    positionals: list[str] = field(default_factory=list)
    no_coverage: bool = False
    use_existing_coverage: bool = False
    coverage_command: str | None = None
    threshold: float | None = None
    changed: bool = False
    changed_since: str | None = None
    output_format: str = "text"


def _take(args: list[str], index: int, option: str) -> str:
    if index + 1 >= len(args) or not args[index + 1] or args[index + 1].startswith("-"):
        raise ValueError(f"{option} requires a value")
    return args[index + 1]


def _finite(value: str, option: str) -> float:
    try:
        number = float(value)
    except ValueError:
        number = math.nan
    if not math.isfinite(number):
        raise ValueError(f"{option} requires a finite number")
    return number


def parse_args(argv: list[str] | None = None) -> Options:
    args = list(sys.argv[1:] if argv is None else argv)
    if any(arg in {"-h", "--help"} for arg in args):
        return Options(action="help", message=HELP, exit_code=0)
    options = Options(action="analyze")
    index = 0
    try:
        while index < len(args):
            arg = args[index]
            if arg in {"-s", "--source-root"}:
                options.source_roots.append(_take(args, index, arg))
                index += 2
                continue
            if arg == "--root":
                options.project_root = Path(_take(args, index, arg))
                index += 2
                continue
            if arg == "--coverage-command":
                options.coverage_command = _take(args, index, arg)
                index += 2
                continue
            if arg == "--threshold":
                options.threshold = _finite(_take(args, index, arg), arg)
                index += 2
                continue
            if arg == "--no-coverage":
                options.no_coverage = True
                index += 1
                continue
            if arg == "--use-existing-coverage":
                options.use_existing_coverage = True
                index += 1
                continue
            if arg == "--changed":
                options.changed = True
                index += 1
                continue
            if arg == "--changed-since":
                options.changed_since = _take(args, index, arg)
                index += 2
                continue
            if arg == "--format":
                value = _take(args, index, arg)
                if value not in {"text", "json"}:
                    raise ValueError("--format must be text or json")
                options.output_format = value
                index += 2
                continue
            if arg.startswith("-"):
                raise ValueError(f"Unknown option: {arg}")
            options.positionals.append(arg)
            index += 1
    except ValueError as exc:
        return Options(action="help", message=f"{exc}\n\n{HELP}", exit_code=1)
    if options.no_coverage and options.coverage_command:
        return Options(
            action="help",
            message=f"--no-coverage cannot be combined with --coverage-command\n\n{HELP}",
            exit_code=1,
        )
    if options.changed and options.changed_since:
        return Options(
            action="help",
            message=f"--changed cannot be combined with --changed-since\n\n{HELP}",
            exit_code=1,
        )
    return options


class CoverageError(Exception):
    """Coverage collection failed in `--changed-since` mode."""


def _git(root: Path, args: list[str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", "-C", str(root), *args],
        check=False,
        capture_output=True,
        text=True,
        encoding="utf-8",
    )


def _changed_files(root: Path) -> list[Path]:
    """Added and modified files from git, including files in new directories.

    Paths come from `git status -z`, which does not quote non-ASCII names.
    They are resolved from the repository root, then limited to `root`, so
    `--root` can be a subdirectory. Deleted files are left out.
    """

    top_result = _git(root, ["rev-parse", "--show-toplevel"])
    if top_result.returncode != 0:
        raise GitError(top_result.returncode, top_result.stderr.strip() or "git status failed")
    status = _git(
        root,
        [
            "status",
            "--porcelain",
            "-z",
            "--no-renames",
            "--untracked-files=all",
            "--",
            ".",
        ],
    )
    if status.returncode != 0:
        raise GitError(status.returncode, status.stderr.strip() or "git status failed")
    top = Path(top_result.stdout.strip())
    limit = root.resolve()
    found: list[Path] = []
    for entry in status.stdout.split("\0"):
        if len(entry) < 4:
            continue
        path = (top / entry[3:]).resolve()
        if path.is_file() and path.is_relative_to(limit):
            found.append(path)
    return found


def _positionals(root: Path, args: list[str]) -> tuple[list[Path], list[str]]:
    existing: list[Path] = []
    filters: list[str] = []
    for arg in args:
        candidate = Path(arg)
        if not candidate.is_absolute():
            candidate = root / arg
        if candidate.exists():
            existing.append(candidate.resolve())
        else:
            filters.append(arg)
    return existing, filters


def _changed_source(root: Path) -> list[Path]:
    return [
        path
        for path in _changed_files(root)
        if language_of(path) is not None and not is_test_file(path)
    ]


def _explicit_files(existing: list[Path]) -> list[Path]:
    files: list[Path] = []
    for path in existing:
        if path.is_dir():
            files.extend(iter_source_files([path]))
        elif language_of(path) is not None:
            files.append(path)
    return files


def _selected(options: Options, root: Path, existing: list[Path]) -> list[Path]:
    if options.changed:
        return _changed_source(root)
    if options.source_roots:
        return iter_source_files([(root / path).resolve() for path in options.source_roots])
    if existing:
        return _explicit_files(existing)
    return iter_source_files([root])


def _apply_filters(files: list[Path], filters: list[str]) -> list[Path]:
    if not filters:
        return files
    return [path for path in files if any(item in path.as_posix() for item in filters)]


def select_files(options: Options) -> list[Path]:
    root = options.project_root.resolve()
    existing, filters = _positionals(root, options.positionals)
    files = _apply_filters(_selected(options, root, existing), filters)
    return sorted({path.resolve() for path in files}, key=lambda path: path.as_posix())


def _show_help(options: Options) -> int:
    stream = sys.stdout if options.exit_code == 0 else sys.stderr
    print(options.message, file=stream, end="" if options.message.endswith("\n") else "\n")
    return options.exit_code


def _bundle_has_reports(bundle: CoverageBundle) -> bool:
    return bool(bundle.lcov or bundle.go_profile or bundle.jacoco or bundle.form_html)


def _coverage_bundle(options: Options, root: Path, files: list[Path]):
    if options.no_coverage:
        return None
    if options.use_existing_coverage:
        return load_bundle(root)
    strict = options.changed_since is not None
    if not options.coverage_command:
        if not strict:
            return load_bundle(root, collect_coverage(root, files))
        failures: list[str] = []
        reports = collect_coverage(root, files, failures=failures)
        if reports is None:
            return load_bundle(root)
        failed = [report for report in reports if report.code != 0]
        if failures or failed or not reports:
            detail = "; ".join(failures) if failures else "Coverage collection failed."
            raise CoverageError(detail)
        bundle = load_bundle(root, reports)
        if not _bundle_has_reports(bundle):
            raise CoverageError("Coverage collection wrote no readable coverage data.")
        return bundle
    previous = report_versions(root) if strict else None
    status = run_coverage(root, files, options.coverage_command)
    if status not in (0, None):
        if strict:
            raise CoverageError(f"Coverage command exited {status}.")
        return CoverageBundle()
    bundle = load_bundle(root, previous=previous)
    if strict and status == 0 and not _bundle_has_reports(bundle):
        raise CoverageError("Coverage command exited 0, but wrote no readable coverage report.")
    return bundle


def _evaluate_threshold(options: Options, entries) -> tuple[bool, float | None, int]:
    """One threshold decision shared by text output, JSON output, and exit code."""

    if options.threshold is None:
        return False, None, 0
    if options.changed_since is not None:
        gated = [entry for entry in entries if entry.changed is True]
        preexisting = sum(
            1
            for entry in entries
            if entry.changed is False and entry.crap is not None and entry.crap > options.threshold
        )
    else:
        gated = entries
        preexisting = 0
    scored = [entry.crap for entry in gated if entry.crap is not None]
    worst = max(scored) if scored else None
    return bool(worst is not None and worst > options.threshold), worst, preexisting


def _emit_report(
    options: Options,
    entries,
    selection: ChangedSelection | None,
    threshold_exceeded: bool,
    preexisting_count: int,
) -> None:
    if options.output_format == "json":
        text = format_json_report(
            entries,
            threshold=options.threshold,
            threshold_exceeded=threshold_exceeded,
            base=selection.base_ref if selection else None,
            base_commit=selection.base_commit if selection else None,
            head_commit=selection.head_commit if selection else None,
        )
    elif selection is not None:
        text = format_changed_report(
            entries,
            selection.base_ref,
            threshold=options.threshold,
            preexisting_count=preexisting_count,
        )
    else:
        text = format_report(entries)
    print(text, end="", flush=True)


def _comparison(options: Options, root: Path) -> ChangedSelection | None:
    if options.changed_since is None:
        return None
    existing, filters = _positionals(root, options.positionals)
    return select_changed_since(
        root, options.changed_since, source_roots=options.source_roots,
        existing=existing, filters=filters,
    )


def run(argv: list[str] | None = None) -> int:
    options = parse_args(argv)
    if options.action == "help":
        return _show_help(options)

    root = options.project_root.resolve()
    try:
        selection = _comparison(options, root)
        files = [item.path for item in selection.files] if selection else select_files(options)
        if not files:
            metrics = write_metrics([], root)
            if options.output_format == "json":
                _emit_report(options, [], selection, False, 0)
            else:
                print("No source files to analyze.")
            print(f"Wrote {metrics}", file=sys.stderr)
            return 0

        if options.output_format == "json":
            with redirect_stdout_to_stderr():
                bundle = _coverage_bundle(options, root, files)
        else:
            bundle = _coverage_bundle(options, root, files)
        if selection and not (options.no_coverage or options.use_existing_coverage):
            if _comparison(options, root) != selection:
                raise DirtyWorktreeError("Git comparison changed during coverage collection.")
        entries = analyze_files(files, root, bundle, changed_selection=selection)
    except DirtyWorktreeError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    except CoverageError as exc:
        print(f"Coverage collection failed: {exc}", file=sys.stderr)
        return 1
    except GitError as exc:
        print(str(exc), file=sys.stderr)
        return exc.code

    metrics = write_metrics(entries, root)
    exceeded, worst, preexisting = _evaluate_threshold(options, entries)
    _emit_report(options, entries, selection, exceeded, preexisting)
    print(f"Wrote {metrics}", file=sys.stderr)
    if exceeded and worst is not None and options.threshold is not None:
        scope = " for changed functions" if selection is not None else ""
        print(
            f"CRAP threshold exceeded{scope}: {worst:.1f} > {options.threshold:.1f}",
            file=sys.stderr,
        )
        return 2
    return 0


def main(argv: list[str] | None = None) -> None:
    sys.exit(run(argv))
