"""Turn source files and coverage into CRAP entries."""

from __future__ import annotations

from pathlib import Path

from crapper.changes import ChangedSelection, classify_file_functions
from crapper.coverage import CoverageBundle
from crapper.crap import make_entry, sort_entries
from crapper.discover import language_of
from crapper.languages import functions_in_file
from crapper.model import Entry, Function


def _coverage(bundle: CoverageBundle | None, function: Function) -> float | None:
    """Percentage for one function.

    None means coverage was not requested (`--no-coverage`). A function the
    report does not mention scores 0%, so it sorts with the other scores
    instead of sinking to the bottom as N/A.
    """

    if bundle is None:
        return None
    found = bundle.percent_for(function)
    if found is None:
        return 0.0
    return found


def _source_path(file: Path, root: Path) -> str:
    try:
        return file.relative_to(root).as_posix()
    except ValueError:
        return file.as_posix()


def analyze_files(
    files: list[Path],
    project_root: Path,
    bundle: CoverageBundle | None,
    *,
    changed_selection: ChangedSelection | None = None,
) -> list[Entry]:
    root = project_root.resolve()
    if bundle is not None:
        bundle.bind_sources([_source_path(file.resolve(), root) for file in files], root)
    changed_by_path = (
        {item.path.resolve(): item for item in changed_selection.files}
        if changed_selection is not None
        else None
    )
    entries: list[Entry] = []
    for file in files:
        file = file.resolve()
        language = language_of(file)
        if language is None:
            continue
        source = file.read_text(encoding="utf-8", errors="replace")
        try:
            relative = file.relative_to(root).as_posix()
        except ValueError:
            relative = file.as_posix()
        functions = functions_in_file(language, source, relative, str(root))
        if changed_selection is not None and changed_by_path is not None:
            changed_file = changed_by_path.get(file)
            if changed_file is not None:
                classifications: list[bool | None] = list(
                    classify_file_functions(
                        changed_file,
                        source,
                        functions,
                        relative,
                        root,
                        changed_selection.repo_root,
                        changed_selection.base_commit,
                    )
                )
            else:
                classifications = [True] * len(functions)
        else:
            classifications = [None] * len(functions)
        for function, changed in zip(functions, classifications, strict=True):
            entries.append(make_entry(function, _coverage(bundle, function), changed=changed))
    return sort_entries(entries)
