"""Committed Git change selection and parsed-member classification."""

from __future__ import annotations

import subprocess
from collections import Counter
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
class ChangedFile:
    """One source file at HEAD that changed since the base commit."""

    path: Path
    old_repo_path: str | None
    status: str


@dataclass(frozen=True)
class ChangedSelection:
    """Committed source changes between `base_ref` and HEAD."""

    base_ref: str
    base_commit: str
    head_commit: str
    repo_root: Path
    files: list[ChangedFile]


def run_git(root: Path, args: list[str], *, text: bool = True) -> subprocess.CompletedProcess:
    if text:
        return subprocess.run(
            ["git", "-C", str(root), *args],
            check=False,
            capture_output=True,
            text=True,
            encoding="utf-8",
        )
    return subprocess.run(["git", "-C", str(root), *args], check=False, capture_output=True)


def _git_ok(root: Path, args: list[str], fallback: str) -> str:
    result = run_git(root, args)
    if result.returncode != 0:
        raise GitError(result.returncode, result.stderr.strip() or fallback)
    return result.stdout


def _resolve_commit(root: Path, ref: str, label: str) -> str:
    if not ref or ref.startswith("-"):
        raise GitError(128, f"Invalid git {label}: {ref}")
    return _git_ok(
        root, ["rev-parse", "--verify", f"{ref}^{{commit}}"], f"Invalid git {label}: {ref}"
    ).strip()


def _parse_name_status_z(output: str) -> list[tuple[str, str | None, str]]:
    tokens = [token for token in output.split("\0") if token]
    entries: list[tuple[str, str | None, str]] = []
    i = 0
    while i < len(tokens):
        status = tokens[i]
        if status.startswith(("R", "C")) and i + 2 < len(tokens):
            entries.append((status, tokens[i + 1], tokens[i + 2]))
            i += 3
        elif i + 1 < len(tokens):
            path = tokens[i + 1]
            entries.append((status, path if status[:1] in {"M", "T"} else None, path))
            i += 2
        else:
            break
    return entries


def select_changed_since(
    root: Path,
    base_ref: str,
    *,
    source_roots: list[str] = (),
    existing: list[Path] = (),
    filters: list[str] = (),
) -> ChangedSelection:
    """Select committed changed source files between `base_ref` and HEAD."""

    limit = root.resolve()
    repo_root = Path(
        _git_ok(limit, ["rev-parse", "--show-toplevel"], "git rev-parse failed").strip()
    ).resolve()
    head_commit = _resolve_commit(limit, "HEAD", "HEAD")
    base_commit = _resolve_commit(limit, base_ref, "base commit")
    diff_out = _git_ok(
        repo_root,
        ["diff", "--name-status", "-z", "-M", "--diff-filter=AMRTC", base_commit, head_commit],
        "git diff failed",
    )

    resolved_roots = [(limit / item).resolve() for item in source_roots]
    resolved_existing = [item.resolve() for item in existing]
    filter_list = list(filters)

    def in_scope(path: Path) -> bool:
        if not path.is_relative_to(limit):
            return False
        if resolved_roots and not any(path == r or path.is_relative_to(r) for r in resolved_roots):
            return False
        if resolved_existing and not any(
            path == ex or path.is_relative_to(ex) for ex in resolved_existing
        ):
            return False
        return not filter_list or any(item in path.as_posix() for item in filter_list)

    selected: list[ChangedFile] = []
    for status, old_repo_path, new_repo_path in _parse_name_status_z(diff_out):
        path = (repo_root / new_repo_path).resolve()
        if in_scope(path) and language_of(path) is not None and not is_test_file(path):
            selected.append(ChangedFile(path=path, old_repo_path=old_repo_path, status=status))

    selected_paths = {item.path for item in selected}
    status_out = _git_ok(
        limit,
        ["status", "--porcelain", "-z", "--no-renames", "--untracked-files=no", "--", "."],
        "git status failed",
    )
    dirty = {
        path
        for entry in status_out.split("\0")
        if len(entry) >= 4
        for path in [(repo_root / entry[3:]).resolve()]
        if path in selected_paths
        or (in_scope(path) and language_of(path) is not None and not is_test_file(path))
    }
    if dirty:
        labels = sorted(
            (p.relative_to(limit).as_posix() if p.is_relative_to(limit) else p.as_posix())
            for p in dirty
        )
        shown = ", ".join(labels[:5]) + (f", and {len(labels) - 5} more" if len(labels) > 5 else "")
        raise DirtyWorktreeError(
            f"Uncommitted changes in source files ({shown}). "
            "Commit or stash changes before running --changed-since, or use --changed."
        )

    files = sorted((f for f in selected if f.path.is_file()), key=lambda f: f.path.as_posix())
    return ChangedSelection(base_ref, base_commit, head_commit, repo_root, files)


def _normalize(text: str) -> str:
    return text.replace("\r\n", "\n").replace("\r", "\n")


def read_base_source(repo_root: Path, base_commit: str, changed: ChangedFile) -> str | None:
    """Read `base_commit`'s source for `changed`, or None when there is no comparable base."""

    if changed.old_repo_path is None:
        return None
    old_abs = (repo_root / changed.old_repo_path).resolve()
    old_lang = language_of(old_abs)
    if old_lang is None or old_lang != language_of(changed.path) or is_test_file(old_abs):
        return None
    if changed.status.startswith("T"):
        ls = run_git(repo_root, ["ls-tree", base_commit, "--", changed.old_repo_path])
        if ls.returncode != 0 or not ls.stdout.strip().startswith("100"):
            return None
    result = run_git(repo_root, ["show", f"{base_commit}:{changed.old_repo_path}"], text=False)
    if result.returncode != 0:
        detail = result.stderr.decode("utf-8", errors="replace").strip()
        raise GitError(
            result.returncode, detail or f"git show failed for {base_commit}:{changed.old_repo_path}"
        )
    return _normalize(result.stdout.decode("utf-8", errors="replace"))


def _direct_nested_spans(functions: list[Function], limit: int) -> dict[int, list[tuple[int, int]]]:
    """Direct child spans for each function in one O(n log n) sweep."""

    valid = sorted(
        (fn.start_byte, -fn.end_byte, idx, fn.end_byte)
        for idx, fn in enumerate(functions)
        if 0 <= fn.start_byte <= fn.end_byte <= limit
    )
    children: dict[int, list[tuple[int, int]]] = {}
    stack: list[tuple[int, int, int]] = []  # (start_byte, end_byte, idx)
    for start, _neg_end, idx, end in valid:
        while stack and stack[-1][1] <= start:
            stack.pop()
        if stack and end <= stack[-1][1] and (start, end) != (stack[-1][0], stack[-1][1]):
            children.setdefault(stack[-1][2], []).append((start, end))
        stack.append((start, end, idx))
    return children


def _owned_texts(source: str, functions: list[Function]) -> list[str]:
    """Normalized source owned by each function, masking separately scored nested entries."""

    data = source.encode("utf-8")
    children = _direct_nested_spans(functions, len(data))
    lines = source.splitlines()
    owned: list[str] = []
    for idx, fn in enumerate(functions):
        if not (0 <= fn.start_byte <= fn.end_byte <= len(data)):
            owned.append(_normalize("\n".join(lines[max(0, fn.start_line - 1) : fn.end_line])))
            continue
        nested = children.get(idx)
        if not nested:
            owned.append(_normalize(data[fn.start_byte : fn.end_byte].decode("utf-8", errors="replace")))
            continue
        parts: list[bytes] = []
        cursor = fn.start_byte
        for n_start, n_end in nested:
            if n_start < cursor:
                continue
            parts.append(data[cursor:n_start])
            parts.append(_NESTED)
            cursor = n_end
        parts.append(data[cursor : fn.end_byte])
        owned.append(_normalize(b"".join(parts).decode("utf-8", errors="replace")))
    return owned


def classify_functions(
    base_source: str | None,
    head_source: str,
    base_functions: list[Function],
    head_functions: list[Function],
) -> list[bool]:
    """Return whether each function in `head_functions` changed (`True`) or is unchanged (`False`)."""

    if not head_functions:
        return []
    if base_source is None:
        return [True] * len(head_functions)
    if _normalize(base_source).lstrip("\ufeff") == _normalize(head_source).lstrip("\ufeff"):
        return [False] * len(head_functions)

    base_counts = Counter(
        (fn.namespace, fn.name, text)
        for fn, text in zip(base_functions, _owned_texts(base_source, base_functions), strict=True)
    )
    changed: list[bool] = []
    for fn, text in zip(head_functions, _owned_texts(head_source, head_functions), strict=True):
        key = (fn.namespace, fn.name, text)
        if base_counts[key] > 0:
            base_counts[key] -= 1
            changed.append(False)
        else:
            changed.append(True)
    return changed


def classify_file_functions(
    changed: ChangedFile,
    head_source: str,
    head_functions: list[Function],
    head_relative: str,
    project_root: Path,
    repo_root: Path,
    base_commit: str,
) -> list[bool]:
    """Classify parsed HEAD functions for one changed file against `base_commit`."""

    language = language_of(changed.path)
    if not head_functions or language is None:
        return []
    base_source = read_base_source(repo_root, base_commit, changed)
    if base_source is None:
        return [True] * len(head_functions)
    if _normalize(base_source).lstrip("\ufeff") == _normalize(head_source).lstrip("\ufeff"):
        return [False] * len(head_functions)
    base_functions = functions_in_file(language, base_source, head_relative, str(project_root))
    return classify_functions(base_source, head_source, base_functions, head_functions)
