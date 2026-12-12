"""Behavior tests for `--changed-since` and `--format json`."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

from crapper import runners
from crapper.cli import parse_args, run


def _write(root: Path, relative: str, text: str) -> Path:
    path = root / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def _git(root: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(root), *args],
        check=True,
        capture_output=True,
        text=True,
        encoding="utf-8",
    ).stdout.strip()


def _repo(root: Path, files: dict[str, str]) -> str:
    _git(root, "init")
    _git(root, "config", "user.email", "test@example.com")
    _git(root, "config", "user.name", "Test")
    for rel, text in files.items():
        _write(root, rel, text)
    return _commit(root, "base")


def _commit(root: Path, msg: str = "commit") -> str:
    _git(root, "add", "-A")
    _git(root, "commit", "-m", msg)
    return _git(root, "rev-parse", "HEAD")


def _run_json(capsys, root: Path, *args: str) -> tuple[int, dict, str]:
    code = run(["--root", str(root), "--format", "json", *args])
    out = capsys.readouterr()
    return code, json.loads(out.out), out.err


def _use_real_runners(monkeypatch, shell) -> None:
    monkeypatch.setattr("crapper.cli.run_coverage", runners.run_coverage)
    monkeypatch.setattr("crapper.cli.collect_coverage", runners.collect_coverage)
    monkeypatch.setattr("crapper.runners.run_shell", shell)
    monkeypatch.setattr("crapper.runners.shutil.which", lambda _name: None)


def test_cli_option_validation_and_help(capsys):
    assert parse_args(["--changed-since", "HEAD~1"]).changed_since == "HEAD~1"
    assert parse_args(["--format", "json"]).output_format == "json"
    assert run(["--help"]) == 0
    help_text = capsys.readouterr().out
    assert "--changed-since" in help_text and "--format" in help_text
    for bad in (
        ["--changed", "--changed-since", "HEAD~1"],
        ["--format", "xml"],
        ["--changed-since"],
        ["--format"],
    ):
        assert run(bad) == 1


def test_changed_since_gates_changed_csharp_members_and_shows_preexisting(tmp_path, capsys):
    base_cs = (
        "namespace Demo;\n"
        "public class Service {\n"
        "  public Service(bool ok) { if (!ok) return; }\n"
        "  public int Legacy(int a, int b, int c, int d, int e) {\n"
        "    return (a>0 && b>0 && c>0 && d>0 && e>0) ? 1 : 0;\n"
        "  }\n"
        "  public int Handle(int x) { return x > 0 ? 1 : 0; }\n"
        "}\n"
    )
    base = _repo(tmp_path, {"src/Service.cs": base_cs})
    head_cs = (
        base_cs.replace("if (!ok) return;", "if (!ok) throw new System.Exception();")
        .replace("x > 0 ? 1 : 0; }", "x > 0 ? 2 : 0; }\n  public int Fresh(int y) => y > 0 ? y : 0;")
    )
    _write(tmp_path, "src/Service.cs", head_cs)
    head = _commit(tmp_path, "edit")
    # Cover constructor, Handle, Fresh; leave Legacy (CC=6, 0% -> CRAP=42.0) uncovered.
    _write(
        tmp_path,
        "target/coverage/lcov.info",
        "SF:src/Service.cs\nDA:3,1\nDA:4,0\nDA:5,0\nDA:7,1\nDA:8,1\nend_of_record\n",
    )

    code, data, _err = _run_json(
        capsys, tmp_path, "--changed-since", base, "--use-existing-coverage", "--threshold", "10"
    )
    assert code == 0
    assert (data["base"], data["base_commit"], data["head_commit"]) == (base, base, head)
    assert data["threshold"] == 10.0 and data["threshold_exceeded"] is False
    by_name = {e["name"]: e for e in data["entries"]}
    assert {k: v["changed"] for k, v in by_name.items()} == {
        "Service": True,
        "Handle": True,
        "Fresh": True,
        "Legacy": False,
    }
    assert by_name["Legacy"]["crap"] == 42.0
    assert (by_name["Handle"]["path"], by_name["Handle"]["language"], by_name["Handle"]["namespace"]) == (
        "src/Service.cs",
        "csharp",
        "Demo.Service",
    )

    # Text report separates changed and unchanged and calls out preexisting violation; EDN stays valid.
    assert run(["--root", str(tmp_path), "--changed-since", base, "--use-existing-coverage", "--threshold", "10"]) == 0
    out = capsys.readouterr().out
    assert "Changed functions (3)" in out
    assert "Unchanged functions in changed files (1)" in out
    assert "Unchanged functions above threshold 10.0: 1" in out
    edn = (tmp_path / ".metrics" / "crap.edn").read_text(encoding="utf-8")
    assert ':name "Handle"' in edn and ':name "Legacy"' in edn

    # Threshold below changed CRAP (2.0) exits 2 and still emits valid JSON.
    code, failed, err = _run_json(
        capsys, tmp_path, "--changed-since", base, "--use-existing-coverage", "--threshold", "1.5"
    )
    assert code == 2 and failed["threshold_exceeded"] is True
    assert "CRAP threshold exceeded for changed functions" in err


def test_deletion_only_edit_line_shifts_deleted_fn_and_overloads(tmp_path, capsys):
    base = _repo(
        tmp_path,
        {
            "src/Calc.cs": (
                "namespace Demo;\nclass Calc {\n"
                "  int Run(int x) {\n    var drop = x;\n    return x;\n  }\n"
                "  int Run(string s) => s.Length;\n"
                "  int Removed() => 42;\n"
                "  int Shifted() => 7;\n"
                "}\n"
            )
        },
    )
    _write(
        tmp_path,
        "src/Calc.cs",
        (
            "// shift\n// shift\nnamespace Demo;\nclass Calc {\n"
            "  int Run(double d) => (int)d;\n"
            "  int Run(int x) {\n    return x;\n  }\n"
            "  int Run(string s) => s.Length;\n"
            "  int Shifted() => 7;\n"
            "}\n"
        ),
    )
    _commit(tmp_path)

    code, data, _ = _run_json(capsys, tmp_path, "--changed-since", base, "--no-coverage")
    assert code == 0
    ordered = sorted(data["entries"], key=lambda e: e["start_line"])
    assert [(e["name"], e["changed"]) for e in ordered] == [
        ("Run", True),      # inserted overload
        ("Run", True),      # deletion-only edit
        ("Run", False),     # untouched shifted overload
        ("Shifted", False), # untouched shifted sibling
    ]


def test_pure_rename_and_rename_with_edit(tmp_path, capsys):
    base = _repo(
        tmp_path,
        {
            "src/old_pure.py": "def alpha(x):\n    return 1 if x else 0\n",
            "src/old_mix.py": "def stay():\n    return 1\n\ndef edit():\n    return 2\n",
        },
    )
    _git(tmp_path, "mv", "src/old_pure.py", "src/new_pure.py")
    _git(tmp_path, "mv", "src/old_mix.py", "src/new_mix.py")
    _write(tmp_path, "src/new_mix.py", "def stay():\n    return 1\n\ndef edit():\n    return 3\n")
    _commit(tmp_path)

    code, pure, _ = _run_json(
        capsys, tmp_path, "--changed-since", base, "--use-existing-coverage", "--threshold", "0", "src/new_pure.py"
    )
    assert code == 0 and [(e["name"], e["changed"]) for e in pure["entries"]] == [("alpha", False)]

    code, mixed, _ = _run_json(capsys, tmp_path, "--changed-since", base, "--no-coverage", "src/new_mix.py")
    assert code == 0
    assert {e["name"]: e["changed"] for e in mixed["entries"]} == {"stay": False, "edit": True}


def test_nested_function_and_lambda_ownership(tmp_path, capsys):
    base = _repo(
        tmp_path,
        {
            "src/routes.ts": (
                "export function register(app: any) {\n"
                "  app.get('/u', (q: any, s: any) => s.json(1));\n"
                "  app.get('/p', (q: any, s: any) => s.json(2));\n"
                "}\n"
                "export function mapIt(xs: number[]) { return xs.map((x) => x + 1); }\n"
            ),
            "src/n.py": "def outer(x):\n    def inner(v): return v + 1\n    return inner(x)\ndef idle(): return 0\n",
            "src/L.cs": "class L { int Host(int x) { int Sub(int v) => v + 1; return Sub(x); } int Idle() => 0; }\n",
        },
    )
    _write(
        tmp_path,
        "src/routes.ts",
        (
            "export function register(app: any) {\n"
            "  app.get('/u', (q: any, s: any) => s.json(9));\n"
            "  app.get('/p', (q: any, s: any) => s.json(2));\n"
            "}\n"
            "export function mapIt(xs: number[]) { return xs.map((x) => x + 2); }\n"
        ),
    )
    _write(tmp_path, "src/n.py", "def outer(x):\n    def inner(v): return v + 2\n    return inner(x)\ndef idle(): return 0\n")
    _write(tmp_path, "src/L.cs", "class L { int Host(int x) { int Sub(int v) => v + 2; return Sub(x); } int Idle() => 0; }\n")
    _commit(tmp_path)

    code, data, _ = _run_json(capsys, tmp_path, "--changed-since", base, "--no-coverage")
    assert code == 0
    assert {e["name"]: e["changed"] for e in data["entries"]} == {
        "register": False,
        "GET /u": True,
        "GET /p": False,
        "mapIt": True,
        "outer": True,
        "idle": False,
        "Host": True,
        "Idle": False,
    }


def test_root_narrowing_empty_and_deleted_file(tmp_path, capsys):
    base = _repo(
        tmp_path,
        {"a/one.py": "def one():\n    return 1\n", "b/two.py": "def two():\n    return 2\n", "gone.py": "def g():\n    return 0\n"},
    )
    _write(tmp_path, "a/one.py", "def one():\n    return 10\n")
    _write(tmp_path, "b/two.py", "def two():\n    return 20\n")
    (tmp_path / "gone.py").unlink()
    _commit(tmp_path)

    code, sub, _ = _run_json(capsys, tmp_path / "a", "--changed-since", base, "--no-coverage")
    assert code == 0 and [(e["path"], e["name"]) for e in sub["entries"]] == [("one.py", "one")]
    assert (tmp_path / "a" / ".metrics" / "crap.edn").is_file()

    code, pos, _ = _run_json(capsys, tmp_path, "--changed-since", base, "--no-coverage", "b")
    assert code == 0 and [e["name"] for e in pos["entries"]] == ["two"]

    code, sr, _ = _run_json(capsys, tmp_path, "--changed-since", base, "--no-coverage", "--source-root", "a")
    assert code == 0 and [e["name"] for e in sr["entries"]] == ["one"]

    code, empty, _ = _run_json(capsys, tmp_path, "--changed-since", "HEAD", "--no-coverage")
    assert code == 0 and empty["entries"] == []
    assert (tmp_path / ".metrics" / "crap.edn").read_text(encoding="utf-8") == "{:entries []}\n"


def test_bad_refs_non_repo_and_dirty_worktree(tmp_path, capsys):
    _write(tmp_path, "a/A.cs", "class A { int Run() => 1; }\n")
    assert run(["--root", str(tmp_path), "--changed-since", "HEAD", "--no-coverage"]) != 0
    assert capsys.readouterr().out == ""

    base = _repo(tmp_path, {"a/A.cs": "class A { int Run() => 1; }\n", "b/B.cs": "class B { int Run() => 2; }\n", "README.md": "x\n"})
    _write(tmp_path, "a/A.cs", "class A { int Run() => 10; }\n")
    _commit(tmp_path)

    # Bad ref exits non-zero with empty stdout.
    assert run(["--root", str(tmp_path), "--changed-since", "no-such-ref", "--no-coverage", "--format", "json"]) != 0
    captured = capsys.readouterr()
    assert captured.out == "" and captured.err.strip()

    # Dirty non-source file and untracked coverage do not block --changed-since.
    _write(tmp_path, "README.md", "dirty\n")
    _write(tmp_path, "target/coverage/lcov.info", "SF:a/A.cs\nDA:1,1\nend_of_record\n")
    code, data, _ = _run_json(capsys, tmp_path, "--changed-since", base, "--use-existing-coverage")
    assert code == 0 and len(data["entries"]) == 1

    # Dirty tracked source file in b/ blocks full scope, but narrowing to clean a/ succeeds.
    _write(tmp_path, "b/B.cs", "class B { int Run() => 99; }\n")
    assert run(["--root", str(tmp_path), "--changed-since", base, "--no-coverage"]) == 1
    assert "Uncommitted changes" in capsys.readouterr().err
    assert run(["--root", str(tmp_path), "--changed-since", base, "--no-coverage", "a"]) == 0
    capsys.readouterr()

    # Unstaged and staged edits in changed source file are both refused.
    _write(tmp_path, "a/A.cs", "class A { int Run() => 999; }\n")
    assert run(["--root", str(tmp_path), "--changed-since", base, "--no-coverage"]) == 1
    assert "a/A.cs" in capsys.readouterr().err
    _git(tmp_path, "add", "a/A.cs")
    assert run(["--root", str(tmp_path), "--changed-since", base, "--no-coverage"]) == 1
    assert "Uncommitted changes" in capsys.readouterr().err


def test_failed_coverage_never_passes_in_changed_since(tmp_path, monkeypatch, capsys):
    base = _repo(
        tmp_path,
        {"package.json": '{"scripts":{"coverage":"fake"}}\n', "src/clock.ts": "export function tick() { return 1 }\n"},
    )
    _write(tmp_path, "src/clock.ts", "export function tick() { return 2 }\n")
    _commit(tmp_path)
    sentinel = '{:entries [{:name "sentinel"}]}\n'
    _write(tmp_path, ".metrics/crap.edn", sentinel)

    def partial(_cmd, cwd):
        _write(Path(cwd), "coverage/lcov.info", "SF:src/clock.ts\nDA:1,1\nend_of_record\n")
        return 1

    for shell in (lambda _c, _d: 1, partial, lambda _c, _d: 0):
        _use_real_runners(monkeypatch, shell)
        assert run(["--root", str(tmp_path), "--changed-since", base, "--threshold", "100"]) == 1
        assert "Coverage collection failed" in capsys.readouterr().err
        assert (tmp_path / ".metrics" / "crap.edn").read_text(encoding="utf-8") == sentinel

    def good(_cmd, cwd):
        _write(Path(cwd), "coverage/lcov.info", "SF:src/clock.ts\nDA:1,1\nend_of_record\n")
        return 0

    _use_real_runners(monkeypatch, good)
    code, data, _ = _run_json(capsys, tmp_path, "--changed-since", base, "--threshold", "100")
    assert code == 0 and data["entries"][0]["crap"] == 1.0


@pytest.mark.parametrize("failure", ["nonzero", "no-output", "empty-record", "dirty-source"])
def test_custom_coverage_must_measure_the_commit(tmp_path, monkeypatch, capsys, failure):
    base = _repo(tmp_path, {"app.py": "def tick(): return 1\n"})
    source = _write(tmp_path, "app.py", "def tick(): return 2\n")
    _commit(tmp_path)
    metrics = _write(tmp_path, ".metrics/crap.edn", "previous")
    stale = _write(tmp_path, "coverage/lcov.info", "SF:app.py\nDA:1,1\nend_of_record\n")

    def command(_cmd, cwd):
        if failure == "empty-record":
            _write(cwd, "target/coverage/lcov.info", "SF:app.py\nend_of_record\n")
        if failure == "dirty-source":
            source.write_text("def tick(): return 3\n", encoding="utf-8")
            _write(cwd, "target/coverage/lcov.info", stale.read_text())
        return 3 if failure == "nonzero" else 0

    _use_real_runners(monkeypatch, command)
    assert run(["--root", str(tmp_path), "--changed-since", base, "--coverage-command", "test"]) == 1
    message = "Uncommitted changes" if failure == "dirty-source" else "Coverage collection failed"
    assert message in capsys.readouterr().err
    assert metrics.read_text() == "previous" and stale.exists()


def test_json_stdout_stays_valid_with_noisy_coverage_and_outside_changed_since(tmp_path, capsys):
    base = _repo(tmp_path, {"src/app.py": "def greet(flag):\n    return 1 if flag else 0\n"})
    _write(tmp_path, "src/app.py", "def greet(flag):\n    return 2 if flag else 0\n")
    _commit(tmp_path)
    # Old branch coverage would take precedence over the new line coverage if read.
    _write(tmp_path, "coverage/lcov.info", "SF:src/app.py\nBRDA:2,0,0,0\nend_of_record\n")

    script = _write(
        tmp_path,
        "cov.py",
        "from pathlib import Path\n"
        "print('NOISY RUNNER STDOUT {not json')\n"
        "p = Path('target/coverage/lcov.info'); p.parent.mkdir(parents=True, exist_ok=True)\n"
        "p.write_text('SF:src/app.py\\nDA:1,1\\nDA:2,1\\nend_of_record\\n', encoding='utf-8')\n",
    )
    completed = subprocess.run(
        [
            sys.executable, "-m", "crapper", "--root", str(tmp_path),
            "--changed-since", base, "--coverage-command", f'"{sys.executable}" "{script}"', "--format", "json",
        ],
        capture_output=True, text=True, encoding="utf-8", check=False,
    )
    assert completed.returncode == 0, completed.stderr
    assert "NOISY RUNNER STDOUT" in completed.stderr and "NOISY RUNNER STDOUT" not in completed.stdout
    entry = json.loads(completed.stdout)["entries"][0]
    assert (entry["path"], entry["language"], entry["name"], entry["start_line"], entry["end_line"]) == (
        "src/app.py", "python", "greet", 1, 2
    )
    assert (entry["complexity"], entry["coverage"], entry["crap"], entry["changed"]) == (2, 100.0, 2.0, True)

    # Normal mode JSON sets changed=null and keeps default text format unchanged.
    code, normal, _ = _run_json(capsys, tmp_path, "--no-coverage")
    assert code == 0 and normal["base"] is None and normal["entries"][0]["changed"] is None
    code, empty, _ = _run_json(capsys, tmp_path, "--no-coverage", "no-such-filter")
    assert code == 0 and empty["entries"] == []
    assert run(["--root", str(tmp_path), "--no-coverage"]) == 0
    assert capsys.readouterr().out.startswith("CRAP Report\n===========\n")


@pytest.mark.parametrize(
    ("rel", "base_src", "head_src", "want_changed", "want_unchanged"),
    [
        pytest.param("src/demo/core.clj", "(ns demo.core)\n(defn keep [] 1)\n(defn edit [x] (if x 1 0))\n", "(ns demo.core)\n(defn keep [] 1)\n(defn edit [x] (if x 2 0))\n", {"edit"}, {"keep"}, id="clojure"),
        pytest.param("src/Demo.java", "package demo;\nclass Demo { int keep() { return 1; } int edit() { return 2; } }\n", "package demo;\nclass Demo { int keep() { return 1; } int edit() { return 3; } }\n", {"edit"}, {"keep"}, id="java"),
        pytest.param("demo.go", "package demo\nfunc Keep() int { return 1 }\nfunc Edit() int { return 2 }\n", "package demo\nfunc Keep() int { return 1 }\nfunc Edit() int { return 3 }\n", {"Edit"}, {"Keep"}, id="go"),
        pytest.param("src/lib.rs", "pub fn keep() -> i32 { 1 }\npub fn edit() -> i32 { 2 }\n", "pub fn keep() -> i32 { 1 }\npub fn edit() -> i32 { 3 }\n", {"edit"}, {"keep"}, id="rust"),
    ],
)
def test_changed_since_other_languages(tmp_path, capsys, rel, base_src, head_src, want_changed, want_unchanged):
    files = {rel: base_src}
    if rel.endswith(".rs"):
        files["Cargo.toml"] = '[package]\nname = "demo"\nversion = "0.1.0"\n'
    base = _repo(tmp_path, files)
    _write(tmp_path, rel, head_src)
    _commit(tmp_path)

    code, data, _ = _run_json(capsys, tmp_path, "--changed-since", base, "--no-coverage")
    assert code == 0
    assert {e["name"] for e in data["entries"] if e["changed"] is True} == want_changed
    assert {e["name"] for e in data["entries"] if e["changed"] is False} == want_unchanged
