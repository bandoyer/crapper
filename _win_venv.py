"""Windows .venv health probe and safe rebuild helper."""

from __future__ import annotations

import importlib
import importlib.metadata
import os
import re
import shutil
import stat
import subprocess
import sys
from pathlib import Path
from typing import NamedTuple

_PACK_DIST = "tree-sitter-language-pack"
_DEP_NAME_RE = re.compile(r"^([A-Za-z0-9][A-Za-z0-9._-]*)")
_SPEC_RE = re.compile(r"^\s*(===|==|!=|<=|>=|~=|<(?!>)|>)\s*(.+?)\s*$")
_PEP440_RE = re.compile(
    r"^\s*"
    r"(?:(?P<epoch>\d+)!)?"
    r"(?P<release>\d+(?:\.\d+)*)"
    r"(?:[-_.]?(?P<pre_l>a|alpha|b|beta|c|rc|pre|preview)[-_.]?(?P<pre_n>\d*))?"
    r"(?:(?:-(?P<post_n1>\d+))|(?:[-_.]?(?P<post_l>post|rev|r)[-_.]?(?P<post_n2>\d*)))?"
    r"(?:[-_.]?(?P<dev_l>dev)[-_.]?(?P<dev_n>\d*))?"
    r"(?:\+[a-z0-9]+(?:[-_.][a-z0-9]+)*)?"
    r"\s*$",
    re.IGNORECASE,
)
_PRE_ORDER = {
    "a": 0,
    "alpha": 0,
    "b": 1,
    "beta": 1,
    "c": 2,
    "rc": 2,
    "pre": 2,
    "preview": 2,
}


class _Version(NamedTuple):
    epoch: int
    raw_release: tuple[int, ...]
    release: tuple[int, ...]
    pre: tuple[int, int] | None
    post: int | None
    dev: int | None

    @property
    def is_final(self) -> bool:
        return self.pre is None and self.post is None and self.dev is None

    def cmp_key(self) -> tuple:
        if self.pre is None and self.post is None and self.dev is not None:
            pre_key = (-2, 0, 0)
        elif self.pre is not None:
            pre_key = (-1, self.pre[0], self.pre[1])
        else:
            pre_key = (0, 0, 0)
        post_key = (0, 0) if self.post is None else (1, self.post)
        dev_key = (1, 0) if self.dev is None else (0, self.dev)
        return (self.epoch, self.release, pre_key, post_key, dev_key)


def _parse_version(text: str) -> _Version | None:
    match = _PEP440_RE.match(text)
    if match is None:
        return None
    epoch = int(match.group("epoch") or 0)
    raw_release = tuple(int(part) for part in match.group("release").split("."))
    release_list = list(raw_release)
    while len(release_list) > 1 and release_list[-1] == 0:
        release_list.pop()
    pre_l = match.group("pre_l")
    pre = (_PRE_ORDER[pre_l.lower()], int(match.group("pre_n") or 0)) if pre_l else None
    post_n1 = match.group("post_n1")
    post_l = match.group("post_l")
    if post_n1 is not None:
        post: int | None = int(post_n1)
    elif post_l:
        post = int(match.group("post_n2") or 0)
    else:
        post = None
    dev_l = match.group("dev_l")
    dev = int(match.group("dev_n") or 0) if dev_l else None
    return _Version(epoch, raw_release, tuple(release_list), pre, post, dev)


def _version_satisfies(version_text: str, specifiers: list[str]) -> bool:
    ver = _parse_version(version_text)
    if ver is None or not specifiers:
        return False
    vk = ver.cmp_key()
    for spec in specifiers:
        match = _SPEC_RE.match(spec)
        if match is None:
            return False
        op, bound_text = match.group(1), match.group(2)
        if op == "===":
            if version_text.strip() != bound_text.strip():
                return False
            continue
        bound = _parse_version(bound_text)
        if bound is None:
            return False
        bk = bound.cmp_key()
        if op == ">=":
            ok = vk >= bk
        elif op == "<=":
            ok = vk <= bk
        elif op == "==":
            ok = vk == bk
        elif op == "!=":
            ok = vk != bk
        elif op == "<":
            ok = vk < bk and not (
                bound.is_final
                and ver.epoch == bound.epoch
                and ver.release == bound.release
            )
        elif op == ">":
            ok = vk > bk and not (
                bound.is_final
                and ver.epoch == bound.epoch
                and ver.release == bound.release
            )
        elif op == "~=":
            if len(bound.raw_release) < 2:
                return False
            prefix = list(bound.raw_release[:-1])
            prefix[-1] += 1
            while len(prefix) > 1 and prefix[-1] == 0:
                prefix.pop()
            upper = _Version(bound.epoch, tuple(prefix), tuple(prefix), None, None, None)
            ok = vk >= bk and (
                vk < upper.cmp_key()
                and not (ver.epoch == upper.epoch and ver.release == upper.release)
            )
        else:
            ok = False
        if not ok:
            return False
    return True


def _language_pack_specifiers(root_dir: Path) -> list[str]:
    import tomllib

    data = tomllib.loads((root_dir / "pyproject.toml").read_text(encoding="utf-8"))
    deps = data.get("project", {}).get("dependencies", [])
    if not isinstance(deps, list):
        return []
    for item in deps:
        if not isinstance(item, str):
            continue
        req = item.split(";", 1)[0].strip()
        match = _DEP_NAME_RE.match(req)
        if match is None:
            continue
        name = re.sub(r"[-_.]+", "-", match.group(1)).lower()
        if name != _PACK_DIST:
            continue
        rest = req[match.end() :].strip()
        if rest.startswith("["):
            end_extra = rest.find("]")
            if end_extra == -1:
                return []
            rest = rest[end_extra + 1 :].strip()
        if rest.startswith("(") and rest.endswith(")"):
            rest = rest[1:-1].strip()
        return [part.strip() for part in rest.split(",") if part.strip()]
    return []


def _is_link_or_reparse(path: Path) -> bool:
    st = os.lstat(path)
    if stat.S_ISLNK(st.st_mode):
        return True
    reparse_attr = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)
    return bool(getattr(st, "st_file_attributes", 0) & reparse_attr)


def _has_valid_pyvenv_cfg(venv_dir: Path) -> bool:
    cfg = venv_dir / "pyvenv.cfg"
    if not os.path.lexists(cfg):
        return False
    try:
        if _is_link_or_reparse(cfg):
            return False
        st = os.lstat(cfg)
        if not stat.S_ISREG(st.st_mode) or st.st_size > 65536:
            return False
        text = cfg.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return False
    for line in text.splitlines():
        key, sep, value = line.partition("=")
        if sep and key.strip().lower() == "home" and value.strip():
            return True
    return False


def _remove_venv(venv_dir: Path, *, fresh: bool) -> int:
    if not os.path.lexists(venv_dir):
        return 0
    try:
        if _is_link_or_reparse(venv_dir):
            print("Refusing to remove .venv: symlink or junction", file=sys.stderr, flush=True)
            return 1
        st = os.lstat(venv_dir)
        if not stat.S_ISDIR(st.st_mode):
            print("Refusing to remove .venv: not a directory", file=sys.stderr, flush=True)
            return 1
        with os.scandir(venv_dir) as entries:
            non_empty = any(entries)
    except OSError as exc:
        print(f"Failed to inspect .venv: {exc}", file=sys.stderr, flush=True)
        return 1

    if not fresh and non_empty and not _has_valid_pyvenv_cfg(venv_dir):
        print("Refusing to remove .venv: not a virtualenv", file=sys.stderr, flush=True)
        return 1

    if not fresh and non_empty:
        print("Removing stale .venv", file=sys.stderr, flush=True)
    try:
        shutil.rmtree(venv_dir)
    except OSError as exc:
        print(f"Failed to remove .venv: {exc}", file=sys.stderr, flush=True)
        return 1
    return 0


def _check_boot() -> int:
    if sys.version_info < (3, 11):
        return 1
    try:
        import ensurepip  # noqa: F401
        import venv  # noqa: F401
    except Exception:
        return 1
    return 0


def _probe(tool: str, root_dir: Path) -> int:
    if sys.flags.utf8_mode != 1:
        print("UTF-8 mode is not enabled.", file=sys.stderr, flush=True)
        return 1
    try:
        importlib.import_module(tool)
        cli = importlib.import_module(f"{tool}.cli")
        if not callable(getattr(cli, "main", None)):
            print(f"{tool}.cli.main is not callable.", file=sys.stderr, flush=True)
            return 1

        import tree_sitter
        import tree_sitter._binding  # noqa: F401

        if not callable(getattr(tree_sitter, "Parser", None)):
            print("tree_sitter.Parser is not callable.", file=sys.stderr, flush=True)
            return 1
        tree_sitter.Parser()

        from tree_sitter_language_pack import download, get_parser

        if not callable(download) or not callable(get_parser):
            print("tree_sitter_language_pack API unavailable.", file=sys.stderr, flush=True)
            return 1

        specifiers = _language_pack_specifiers(root_dir)
        if not specifiers:
            print(
                f"Missing {_PACK_DIST} version bounds in pyproject.toml.",
                file=sys.stderr,
                flush=True,
            )
            return 1
        installed = importlib.metadata.version(_PACK_DIST)
        if not _version_satisfies(installed, specifiers):
            print(
                f"{_PACK_DIST} {installed} does not satisfy {','.join(specifiers)}.",
                file=sys.stderr,
                flush=True,
            )
            return 1
    except Exception as exc:
        print(f"Health probe failed: {exc}", file=sys.stderr, flush=True)
        return 1
    return 0


def _ensure(tool: str, root_dir: Path, boot_name: str) -> int:
    venv_dir = root_dir / ".venv"
    venv_py = venv_dir / "Scripts" / "python.exe"
    label = "py -3" if boot_name == "py" else "python"

    rc = _remove_venv(venv_dir, fresh=False)
    if rc != 0:
        return rc

    created_fresh = True
    try:
        print(f"Making .venv with {label}", file=sys.stderr, flush=True)
        make_proc = subprocess.run(
            [sys.executable, "-I", "-X", "utf8", "-m", "venv", str(venv_dir)],
            stdout=sys.stderr,
            check=False,
        )
        if make_proc.returncode != 0:
            return make_proc.returncode or 1

        pip_proc = subprocess.run(
            [str(venv_py), "-I", "-X", "utf8", "-m", "pip", "install", "-e", str(root_dir)],
            stdout=sys.stderr,
            check=False,
        )
        if pip_proc.returncode != 0:
            return pip_proc.returncode or 1

        probe_proc = subprocess.run(
            [
                str(venv_py),
                "-I",
                "-X",
                "utf8",
                os.path.abspath(__file__),
                "probe",
                tool,
                str(root_dir),
            ],
            stdout=sys.stderr,
            check=False,
        )
        if probe_proc.returncode != 0:
            print("Installed .venv failed health check.", file=sys.stderr, flush=True)
            return probe_proc.returncode or 1

        created_fresh = False
        return 0
    finally:
        if created_fresh:
            _remove_venv(venv_dir, fresh=True)


def main(argv: list[str]) -> int:
    if len(argv) < 2:
        return 2
    cmd = argv[1]
    if cmd == "check-boot":
        return _check_boot()
    if cmd == "probe" and len(argv) == 4:
        return _probe(argv[2], Path(os.path.abspath(argv[3])))
    if cmd == "ensure" and len(argv) == 5:
        return _ensure(argv[2], Path(os.path.abspath(argv[3])), argv[4])
    return 2


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
