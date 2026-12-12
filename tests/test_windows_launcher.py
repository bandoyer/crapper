"""Real Windows launcher regression tests for crapper.cmd."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="Windows launcher tests")

REPO_ROOT = Path(__file__).resolve().parents[1]
TOOL = "crapper"


def _base_python() -> str:
    candidate = getattr(sys, "_base_executable", "")
    if candidate and Path(candidate).is_file():
        return candidate
    return sys.executable


def _copy_repo(dest: Path) -> Path:
    dest.mkdir(parents=True, exist_ok=True)
    for name in ("pyproject.toml", "README.md", "LICENSE", f"{TOOL}.cmd", "_win_venv.py"):
        shutil.copy2(REPO_ROOT / name, dest / name)
    shutil.copytree(
        REPO_ROOT / "src",
        dest / "src",
        ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "*.egg-info"),
    )
    return dest


def _make_venv(venv: Path) -> None:
    subprocess.run([_base_python(), "-m", "venv", str(venv)], check=True)


def _run_launcher(
    launcher: Path,
    args: list[str],
    *,
    cwd: Path,
    env: dict[str, str] | None = None,
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["cmd.exe", "/d", "/c", "call", str(launcher), *args],
        cwd=cwd,
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )


def _make_junction(link: Path, target: Path) -> None:
    completed = subprocess.run(
        ["cmd.exe", "/d", "/c", "mklink", "/J", str(link), str(target)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert completed.returncode == 0, completed.stdout + completed.stderr


def _write_cmd(path: Path, body: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(body.replace("\r\n", "\n").replace("\n", "\r\n").encode("utf-8"))


def _dead_python_env(bin_dir: Path) -> dict[str, str]:
    _write_cmd(bin_dir / "py.cmd", "@echo off\nexit /b 1\n")
    _write_cmd(bin_dir / "python.cmd", "@echo off\nexit /b 1\n")
    system32 = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32"
    return {**os.environ, "PATH": f"{bin_dir};{system32}"}


def _assert_pack_version_in_range(venv_py: Path) -> None:
    pack_version = subprocess.run(
        [
            str(venv_py),
            "-I",
            "-X",
            "utf8",
            "-c",
            "import importlib.metadata as m; print(m.version('tree-sitter-language-pack'))",
        ],
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()
    match = re.match(r"^(\d+)\.(\d+)(?:\.(\d+))?", pack_version)
    assert match is not None, pack_version
    parts = (int(match.group(1)), int(match.group(2)), int(match.group(3) or 0))
    assert (1, 12, 5) <= parts < (1, 26, 0), pack_version


def _assert_recovered(completed: subprocess.CompletedProcess[str], marker: Path) -> None:
    assert completed.returncode == 0, completed.stdout + completed.stderr
    assert f"Usage: {TOOL}" in completed.stdout
    assert "Removing stale .venv" in completed.stderr
    assert "Successfully installed" in completed.stderr
    assert "Successfully installed" not in completed.stdout
    assert not marker.exists()


def test_first_use_reuse_utf8_cwd_args_and_exit_status(tmp_path: Path) -> None:
    tool_dir = _copy_repo(tmp_path / "my tool")
    project_dir = tmp_path / "my project"
    project_dir.mkdir()
    launcher = tool_dir / f"{TOOL}.cmd"

    first = _run_launcher(launcher, ["--help"], cwd=project_dir)
    assert first.returncode == 0, first.stdout + first.stderr
    assert f"Usage: {TOOL}" in first.stdout
    assert "−" in first.stdout
    assert "Making .venv" in first.stderr
    assert "Successfully installed" in first.stderr
    assert "Making .venv" not in first.stdout
    assert "Successfully installed" not in first.stdout

    venv_py = tool_dir / ".venv" / "Scripts" / "python.exe"
    assert venv_py.is_file()
    _assert_pack_version_in_range(venv_py)

    sentinel = tool_dir / ".venv" / "reused.sentinel"
    sentinel.write_text("keep", encoding="utf-8")

    # Uppercase invocation reuses a healthy .venv even without working py/python on PATH.
    second = _run_launcher(
        tool_dir / f"{TOOL.upper()}.CMD",
        ["--help"],
        cwd=project_dir,
        env=_dead_python_env(tmp_path / "no system python"),
    )
    assert second.returncode == 0, second.stdout + second.stderr
    assert f"Usage: {TOOL}" in second.stdout
    assert second.stderr == ""
    assert sentinel.is_file()

    # Verify CWD preservation, argument forwarding, and exit codes (2 and 1).
    (project_dir / "src").mkdir()
    (project_dir / "src" / "demo.clj").write_text(
        "(ns demo.core)\n\n(defn choose [x]\n  (if x 1 0))\n",
        encoding="utf-8",
    )
    threshold_fail = _run_launcher(
        launcher,
        ["--use-existing-coverage", "--threshold", "0"],
        cwd=project_dir,
    )
    assert threshold_fail.returncode == 2, threshold_fail.stdout + threshold_fail.stderr
    assert (project_dir / ".metrics" / "crap.edn").is_file()
    assert sentinel.is_file()

    bad_opt = _run_launcher(launcher, ["--not-an-option"], cwd=project_dir)
    assert bad_opt.returncode == 1, bad_opt.stdout + bad_opt.stderr
    assert bad_opt.stdout == ""
    assert bad_opt.stderr != ""


def test_recovers_from_dead_python_without_following_nested_junction(tmp_path: Path) -> None:
    tool_dir = _copy_repo(tmp_path / "dead tool")
    launcher = tool_dir / f"{TOOL}.cmd"
    venv = tool_dir / ".venv"
    _make_venv(venv)

    missing_home = tmp_path / "removed-python-312"
    cfg = venv / "pyvenv.cfg"
    rewritten = []
    for line in cfg.read_text(encoding="utf-8").splitlines():
        lower = line.lower()
        if lower.startswith("home"):
            rewritten.append(f"home = {missing_home}")
        elif lower.startswith("executable"):
            rewritten.append(f"executable = {missing_home}\\python.exe")
        elif lower.startswith("base-executable"):
            rewritten.append(f"base-executable = {missing_home}\\python.exe")
        else:
            rewritten.append(line)
    cfg.write_text("\n".join(rewritten) + "\n", encoding="utf-8")

    dead_probe = subprocess.run(
        [str(venv / "Scripts" / "python.exe"), "-c", "pass"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert dead_probe.returncode != 0

    marker = venv / "stale.marker"
    marker.write_text("stale", encoding="utf-8")
    outside = tmp_path / "outside target"
    outside.mkdir()
    secret = outside / "keep.txt"
    secret.write_text("do-not-delete", encoding="utf-8")
    _make_junction(venv / "Lib" / "linked_outside", outside)

    recovered = _run_launcher(launcher, ["--help"], cwd=tmp_path)
    _assert_recovered(recovered, marker)
    assert secret.read_text(encoding="utf-8") == "do-not-delete"


def test_recovers_from_stale_native_binding_when_package_import_still_works(tmp_path: Path) -> None:
    tool_dir = _copy_repo(tmp_path / "stale native")
    launcher = tool_dir / f"{TOOL}.cmd"
    venv = tool_dir / ".venv"
    _make_venv(venv)

    site_packages = venv / "Lib" / "site-packages"
    (site_packages / f"{TOOL}.pth").write_text(str(tool_dir / "src") + "\n", encoding="utf-8")
    ts_dir = site_packages / "tree_sitter"
    ts_dir.mkdir(parents=True, exist_ok=True)
    (ts_dir / "__init__.py").write_text("from ._binding import Parser\n", encoding="utf-8")
    stale_pyd = ts_dir / "_binding.cp300-win_amd64.pyd"
    stale_pyd.write_bytes(b"stale-abi")
    pack_dir = site_packages / "tree_sitter_language_pack"
    pack_dir.mkdir(parents=True, exist_ok=True)
    (pack_dir / "__init__.py").write_text(
        "def download(langs):\n    return None\n\ndef get_parser(lang):\n    return None\n",
        encoding="utf-8",
    )

    venv_py = venv / "Scripts" / "python.exe"
    assert subprocess.run([str(venv_py), "-I", "-c", f"import {TOOL}, {TOOL}.cli"], check=False).returncode == 0
    assert subprocess.run([str(venv_py), "-I", "-c", "import tree_sitter"], check=False).returncode != 0

    marker = venv / "stale.marker"
    marker.write_text("stale", encoding="utf-8")

    recovered = _run_launcher(launcher, ["--help"], cwd=tmp_path)
    _assert_recovered(recovered, marker)
    assert not stale_pyd.exists()
    assert (
        subprocess.run(
            [str(venv_py), "-I", "-c", "import tree_sitter, tree_sitter._binding; tree_sitter.Parser()"],
            check=False,
        ).returncode
        == 0
    )


def test_recovers_from_missing_download_api_when_package_import_still_works(tmp_path: Path) -> None:
    tool_dir = _copy_repo(tmp_path / "missing download")
    launcher = tool_dir / f"{TOOL}.cmd"
    first = _run_launcher(launcher, ["--help"], cwd=tmp_path)
    assert first.returncode == 0, first.stdout + first.stderr

    venv = tool_dir / ".venv"
    venv_py = venv / "Scripts" / "python.exe"
    pack_init = venv / "Lib" / "site-packages" / "tree_sitter_language_pack" / "__init__.py"
    assert pack_init.is_file()
    pack_init.write_text("def get_parser(language):\n    return None\n", encoding="utf-8")

    assert subprocess.run([str(venv_py), "-I", "-c", f"import {TOOL}, tree_sitter"], check=False).returncode == 0
    assert (
        subprocess.run(
            [str(venv_py), "-I", "-c", "from tree_sitter_language_pack import download"],
            check=False,
        ).returncode
        != 0
    )

    marker = venv / "stale.marker"
    marker.write_text("stale", encoding="utf-8")

    recovered = _run_launcher(launcher, ["--help"], cwd=tmp_path)
    _assert_recovered(recovered, marker)
    assert (
        subprocess.run(
            [
                str(venv_py),
                "-I",
                "-c",
                "from tree_sitter_language_pack import download, get_parser; "
                "assert callable(download) and callable(get_parser)",
            ],
            check=False,
        ).returncode
        == 0
    )


def test_recovers_from_out_of_range_language_pack_once(tmp_path: Path) -> None:
    tool_dir = _copy_repo(tmp_path / "out of range pack")
    launcher = tool_dir / f"{TOOL}.cmd"
    first = _run_launcher(launcher, ["--help"], cwd=tmp_path)
    assert first.returncode == 0, first.stdout + first.stderr

    venv = tool_dir / ".venv"
    venv_py = venv / "Scripts" / "python.exe"
    site_packages = venv / "Lib" / "site-packages"
    dist_infos = list(site_packages.glob("tree_sitter_language_pack-*.dist-info"))
    assert len(dist_infos) == 1, dist_infos
    out_of_range = site_packages / "tree_sitter_language_pack-1.29.0.dist-info"
    dist_infos[0].rename(out_of_range)
    metadata = out_of_range / "METADATA"
    metadata.write_text(
        re.sub(
            r"(?m)^Version:\s*.*$",
            "Version: 1.29.0",
            metadata.read_text(encoding="utf-8"),
            count=1,
        ),
        encoding="utf-8",
    )

    precheck = subprocess.run(
        [
            str(venv_py),
            "-I",
            "-X",
            "utf8",
            "-c",
            f"import importlib.metadata as m, {TOOL}, {TOOL}.cli, tree_sitter, tree_sitter._binding; "
            "from tree_sitter_language_pack import download, get_parser; "
            "tree_sitter.Parser(); "
            "assert m.version('tree-sitter-language-pack') == '1.29.0'; "
            "assert callable(download) and callable(get_parser)",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert precheck.returncode == 0, precheck.stdout + precheck.stderr

    marker = venv / "stale.marker"
    marker.write_text("stale", encoding="utf-8")

    env = {**os.environ, "PYTHONOPTIMIZE": "2"}
    repaired = _run_launcher(launcher, ["--help"], cwd=tmp_path, env=env)
    _assert_recovered(repaired, marker)
    _assert_pack_version_in_range(venv_py)

    sentinel = venv / "reused.sentinel"
    sentinel.write_text("keep", encoding="utf-8")
    reused = _run_launcher(launcher, ["--help"], cwd=tmp_path, env=env)
    assert reused.returncode == 0, reused.stdout + reused.stderr
    assert f"Usage: {TOOL}" in reused.stdout
    assert reused.stderr == ""
    assert sentinel.is_file()


def test_recovers_from_interrupted_install_despite_cwd_and_pythonpath_shadow(
    tmp_path: Path,
) -> None:
    tool_dir = _copy_repo(tmp_path / "interrupted tool")
    launcher = tool_dir / f"{TOOL}.cmd"
    venv = tool_dir / ".venv"
    _make_venv(venv)
    marker = venv / "stale.marker"
    marker.write_text("partial", encoding="utf-8")

    shadow_dir = tmp_path / "shadow cwd"
    (shadow_dir / TOOL).mkdir(parents=True)
    (shadow_dir / TOOL / "__init__.py").write_text("", encoding="utf-8")
    (shadow_dir / TOOL / "cli.py").write_text("def main():\n    print('SHADOWED')\n", encoding="utf-8")
    (shadow_dir / "tree_sitter").mkdir()
    (shadow_dir / "tree_sitter" / "__init__.py").write_text("class Parser:\n    pass\n", encoding="utf-8")
    (shadow_dir / "tree_sitter" / "_binding.py").write_text("", encoding="utf-8")
    (shadow_dir / "tree_sitter_language_pack.py").write_text(
        "def download(langs):\n    return None\n\ndef get_parser(lang):\n    return None\n",
        encoding="utf-8",
    )
    fake_dist = shadow_dir / "tree_sitter_language_pack-1.25.0.dist-info"
    fake_dist.mkdir()
    (fake_dist / "METADATA").write_text(
        "Metadata-Version: 2.1\nName: tree-sitter-language-pack\nVersion: 1.25.0\n",
        encoding="utf-8",
    )

    shadow_env = {**os.environ, "PYTHONPATH": str(shadow_dir), "PYTHONOPTIMIZE": "2"}
    recovered = _run_launcher(launcher, ["--help"], cwd=shadow_dir, env=shadow_env)
    _assert_recovered(recovered, marker)
    assert "SHADOWED" not in recovered.stdout

    reused = _run_launcher(launcher, ["--help"], cwd=shadow_dir, env=shadow_env)
    assert reused.returncode == 0, reused.stdout + reused.stderr
    assert f"Usage: {TOOL}" in reused.stdout
    assert "SHADOWED" not in reused.stdout
    assert reused.stderr == ""


def test_falls_back_to_python_when_py_launcher_is_unusable(tmp_path: Path) -> None:
    tool_dir = _copy_repo(tmp_path / "fallback tool")
    launcher = tool_dir / f"{TOOL}.cmd"
    fake_bin = tmp_path / "fake bin"
    _write_cmd(fake_bin / "py.cmd", "@echo off\nexit /b 1\n")
    _write_cmd(fake_bin / "python.cmd", f'@echo off\n"{_base_python()}" %*\n')

    env = {**os.environ, "PATH": f"{fake_bin};{os.environ.get('PATH', '')}"}
    completed = _run_launcher(launcher, ["--help"], cwd=tmp_path, env=env)
    assert completed.returncode == 0, completed.stdout + completed.stderr
    assert f"Usage: {TOOL}" in completed.stdout
    assert "Making .venv with python" in completed.stderr
    assert "Making .venv with py -3" not in completed.stderr


def test_fresh_install_failure_removes_partial_venv(tmp_path: Path) -> None:
    tool_dir = _copy_repo(tmp_path / "failing install")
    launcher = tool_dir / f"{TOOL}.cmd"
    empty_wheels = tmp_path / "empty wheels"
    empty_wheels.mkdir()

    env = {
        **os.environ,
        "PIP_NO_INDEX": "1",
        "PIP_FIND_LINKS": str(empty_wheels),
        "PIP_NO_CACHE_DIR": "1",
        "PIP_DISABLE_PIP_VERSION_CHECK": "1",
    }
    completed = _run_launcher(launcher, ["--help"], cwd=tmp_path, env=env)
    assert completed.returncode != 0
    assert completed.stdout == ""
    assert completed.stderr != ""
    assert not (tool_dir / ".venv").exists()


def test_no_destructive_removal_without_bootstrap_python(tmp_path: Path) -> None:
    tool_dir = _copy_repo(tmp_path / "no python")
    launcher = tool_dir / f"{TOOL}.cmd"
    venv = tool_dir / ".venv"
    venv.mkdir()
    (venv / "pyvenv.cfg").write_text("home = C:\\missing\n", encoding="utf-8")
    keep = venv / "keep.marker"
    keep.write_text("keep", encoding="utf-8")

    completed = _run_launcher(
        launcher,
        ["--help"],
        cwd=tmp_path,
        env=_dead_python_env(tmp_path / "dead bin"),
    )
    assert completed.returncode != 0
    assert completed.stdout == ""
    assert "No usable Python" in completed.stderr
    assert keep.is_file()


def test_refuses_to_remove_unsafe_venv_targets(tmp_path: Path) -> None:
    # 1. .venv is a directory junction pointing elsewhere.
    tool_dir = _copy_repo(tmp_path / "junction tool")
    outside = tmp_path / "outside data"
    outside.mkdir()
    secret = outside / "secret.txt"
    secret.write_text("precious", encoding="utf-8")
    venv_link = tool_dir / ".venv"
    _make_junction(venv_link, outside)
    try:
        refused = _run_launcher(tool_dir / f"{TOOL}.cmd", ["--help"], cwd=tmp_path)
        assert refused.returncode != 0
        assert refused.stdout == ""
        assert "Refusing to remove .venv" in refused.stderr
        assert secret.read_text(encoding="utf-8") == "precious"
        assert os.path.lexists(venv_link)
    finally:
        if os.path.lexists(venv_link):
            os.rmdir(venv_link)

    # 2. .venv has Scripts\python.exe and unrelated files, but no pyvenv.cfg.
    stub_venv = tmp_path / "stub source"
    _make_venv(stub_venv)
    py_only_dir = _copy_repo(tmp_path / "scripts python only")
    py_only_venv = py_only_dir / ".venv"
    (py_only_venv / "Scripts").mkdir(parents=True)
    fake_py = py_only_venv / "Scripts" / "python.exe"
    shutil.copy2(stub_venv / "Scripts" / "python.exe", fake_py)
    assert subprocess.run([str(fake_py), "-c", "pass"], capture_output=True, check=False).returncode != 0
    py_only_notes = py_only_venv / "notes.txt"
    py_only_notes.write_text("user notes", encoding="utf-8")

    refused_py_only = _run_launcher(py_only_dir / f"{TOOL}.cmd", ["--help"], cwd=tmp_path)
    assert refused_py_only.returncode != 0
    assert refused_py_only.stdout == ""
    assert "Refusing to remove .venv" in refused_py_only.stderr
    assert fake_py.is_file()
    assert py_only_notes.read_text(encoding="utf-8") == "user notes"

    # 3. .venv is a non-empty unrelated directory without pyvenv.cfg.
    unrelated_dir = _copy_repo(tmp_path / "unrelated tool")
    unrelated_venv = unrelated_dir / ".venv"
    unrelated_venv.mkdir()
    notes = unrelated_venv / "notes.txt"
    notes.write_text("user notes", encoding="utf-8")

    refused_dir = _run_launcher(unrelated_dir / f"{TOOL}.cmd", ["--help"], cwd=tmp_path)
    assert refused_dir.returncode != 0
    assert refused_dir.stdout == ""
    assert "Refusing to remove .venv" in refused_dir.stderr
    assert notes.read_text(encoding="utf-8") == "user notes"

    # 4. .venv has a pyvenv.cfg without an actual venv marker plus unrelated files.
    bogus_cfg_dir = _copy_repo(tmp_path / "bogus cfg tool")
    bogus_venv = bogus_cfg_dir / ".venv"
    bogus_venv.mkdir()
    (bogus_venv / "pyvenv.cfg").write_text("not a venv\n", encoding="utf-8")
    bogus_notes = bogus_venv / "notes.txt"
    bogus_notes.write_text("keep me", encoding="utf-8")

    refused_cfg = _run_launcher(bogus_cfg_dir / f"{TOOL}.cmd", ["--help"], cwd=tmp_path)
    assert refused_cfg.returncode != 0
    assert refused_cfg.stdout == ""
    assert "Refusing to remove .venv" in refused_cfg.stderr
    assert bogus_notes.read_text(encoding="utf-8") == "keep me"

    # 5. .venv is a regular file, not a directory.
    file_dir = _copy_repo(tmp_path / "file venv tool")
    file_venv = file_dir / ".venv"
    file_venv.write_text("plain file", encoding="utf-8")

    refused_file = _run_launcher(file_dir / f"{TOOL}.cmd", ["--help"], cwd=tmp_path)
    assert refused_file.returncode != 0
    assert refused_file.stdout == ""
    assert "Refusing to remove .venv" in refused_file.stderr
    assert file_venv.read_text(encoding="utf-8") == "plain file"
