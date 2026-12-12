"""Committed Git change selection and parsed-member classification."""

from __future__ import annotations

import subprocess
from collections import Counter
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from pathlib import Path

from crapper.discover import is_test_file, language_of
from crapper.languages import functions_in_file
from crapper.model import Function

_NESTED = b"\x00<nested>\x00"


class GitError(Exception):
    """git could not describe the repository or revision. `code` is git's status."""

    def __init__(self, code: int, message: str) -> None:
        super().__init__(message)
        self.code = code


class DirtyWorktreeError(Exception):
    """Uncommitted tracked source changes conflict with `--changed-since`."""


@dataclass(frozen=True)
class ChangedSelection:
    """Committed source changes between `base_ref` and HEAD."""

    base_ref: str
    base_commit: str
    head_commit: str
    repo_root: Path
    # Map each file at HEAD to its path at the base commit, if any.
    files: dict[Path, str | None]


def git_output(root: Path, args: list[str], fallback: str) -> str:
    result = subprocess.run(
        ["git", "-C", str(root), *args], check=False, capture_output=True,
        text=True, encoding="utf-8", errors="replace",
    )
    if result.returncode != 0:
        raise GitError(result.returncode, result.stderr.strip() or fallback)
    return result.stdout


def _resolve_commit(root: Path, ref: str, label: str) -> str:
    if not ref or ref.startswith("-"):
        raise GitError(128, f"Invalid git {label}: {ref}")
    return git_output(
        root, ["rev-parse", "--verify", f"{ref}^{{commit}}"], f"Invalid git {label}: {ref}"
    ).strip()


def _changed_paths(output: str) -> Iterator[tuple[str, str | None]]:
    """Read NUL-delimited git diff --name-status -M records, including both rename paths."""
    tokens = iter(output.split("\0"))
    for status in tokens:
        if not status:
            break
        path = next(tokens)
        if status.startswith("R"):
            yield next(tokens), path
        else:
            # Added files and type changes have no comparable source blob.
            yield path, path if status == "M" else None


def select_changed_since(
    root: Path,
    base_ref: str,
    *,
    source_roots: Sequence[str] = (),
    existing: Sequence[Path] = (),
    filters: Sequence[str] = (),
) -> ChangedSelection:
    """Select committed changed source files between `base_ref` and HEAD."""

    limit = root.resolve()
    repo_root = Path(
        git_output(limit, ["rev-parse", "--show-toplevel"], "git rev-parse failed").strip()
    ).resolve()
    head_commit = _resolve_commit(limit, "HEAD", "HEAD")
    base_commit = _resolve_commit(limit, base_ref, "base commit")
    diff_out = git_output(
        repo_root,
        ["diff", "--name-status", "-z", "-M", "--diff-filter=AMRT", base_commit, head_commit],
        "git diff failed",
    )

    roots = [(limit / item).resolve() for item in source_roots]

    def in_scope(path: Path) -> bool:
        return (
            path.is_relative_to(limit)
            and language_of(path) is not None
            and not is_test_file(path)
            and (not roots or any(path.is_relative_to(r) for r in roots))
            and (not existing or any(path.is_relative_to(p) for p in existing))
            and (not filters or any(item in path.as_posix() for item in filters))
        )

    selected = {}
    for name, old_name in _changed_paths(diff_out):
        path = repo_root / name
        if in_scope(path) and path.is_file() and not path.is_symlink():
            selected[path] = old_name

    status_out = git_output(
        limit,
        ["status", "--porcelain", "-z", "--no-renames", "--untracked-files=no", "--", "."],
        "git status failed",
    )
    dirty = []
    for entry in status_out.split("\0"):
        if entry:
            path = repo_root / entry[3:]
            if in_scope(path):
                dirty.append(path.relative_to(limit).as_posix())
    if dirty:
        shown = ", ".join(dirty[:5]) + (f", and {len(dirty) - 5} more" if len(dirty) > 5 else "")
        raise DirtyWorktreeError(
            f"Uncommitted changes in source files ({shown}). "
            "Commit or stash changes before running --changed-since, or use --changed."
        )
    return ChangedSelection(base_ref, base_commit, head_commit, repo_root, selected)


def _fingerprints(source: str, functions: list[Function]) -> Iterator[tuple[str, str, bytes]]:
    """Compare exact function text, omitting children that get their own scores."""
    data = source.encode("utf-8")
    children: dict[Function, list[Function]] = {}
    stack: list[Function] = []
    for fn in sorted(functions, key=lambda f: (f.start_byte, -f.end_byte)):
        while stack and fn.start_byte >= stack[-1].end_byte:
            stack.pop()
        if stack and fn.end_byte <= stack[-1].end_byte:
            children.setdefault(stack[-1], []).append(fn)
        stack.append(fn)

    for fn in functions:
        cursor = fn.start_byte
        parts = []
        for child in children.get(fn, ()):
            parts.append(data[cursor:child.start_byte])
            cursor = child.end_byte
        parts.append(data[cursor:fn.end_byte])
        yield fn.namespace, fn.name, _NESTED.join(parts)


def classify_file_functions(
    selection: ChangedSelection,
    file: Path,
    root: Path,
    source: str,
    functions: list[Function],
) -> list[bool]:
    """Match each HEAD function to at most one identical definition at the base."""
    if not functions:
        return []
    old_name = selection.files[file]
    language = functions[0].language
    if (
        old_name is None
        or language_of(old_name) != language
        or is_test_file(selection.repo_root / old_name)
    ):
        return [True] * len(functions)

    blob = f"{selection.base_commit}:{old_name}"
    base = git_output(selection.repo_root, ["show", blob], f"git show failed for {blob}")
    if base.lstrip("\ufeff") == source.lstrip("\ufeff"):
        return [False] * len(functions)

    # Use the current path for both parses so a rename preserves path-derived namespaces.
    original = functions_in_file(language, base, functions[0].path, str(root))
    remaining = Counter(_fingerprints(base, original))
    changed = []
    for key in _fingerprints(source, functions):
        changed.append(remaining[key] <= 0)
        remaining[key] -= 1
    return changed
