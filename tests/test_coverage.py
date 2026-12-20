import pytest

from crapper.analyze import analyze_files
from crapper.coverage import (
    CoverageBundle,
    Report,
    go_percent,
    load_bundle,
    parse_form_coverage,
    parse_go_profile,
    parse_jacoco_index,
    parse_lcov,
)
from crapper.model import Function


def function(**kwargs):
    defaults = dict(
        name="choose",
        namespace="demo.core",
        complexity=2,
        start_line=3,
        end_line=5,
        path="src/demo/core.clj",
        language="clojure",
        jacoco_class=None,
    )
    defaults.update(kwargs)
    return Function(**defaults)


def test_cloverage_form_counts_and_lcov_lines():
    html = '<span class="pc" title="1 out of 2 forms covered">   4&nbsp;&nbsp;(if x 1)</span>'
    assert parse_form_coverage(html) == {4: (1, 2)}
    lcov = "SF:src/demo/core.clj\nDA:3,1\nDA:4,0\nDA:9,3\nend_of_record\n"
    parsed = parse_lcov(lcov)
    bundle = CoverageBundle(lcov=parsed, form_html={"src/demo/core.clj": {4: (1, 2)}})
    # Form HTML wins over LCOV for Clojure, matching crap4clj.
    assert bundle.percent_for(function(start_line=3, end_line=5)) == 50.0


def test_lcov_percentage_when_there_is_no_html():
    lcov = parse_lcov("SF:src/demo/core.clj\nDA:3,1\nDA:4,0\nend_of_record\n")
    bundle = CoverageBundle(lcov=lcov)
    assert bundle.percent_for(function(start_line=3, end_line=4)) == 50.0
    assert bundle.percent_for(function(path="src/missing.clj")) is None


def test_lcov_branch_records_override_line_hits():
    text = "SF:src/demo/app.ts\nDA:2,1\nDA:3,1\nBRDA:3,0,0,1\nBRDA:3,0,1,-\nend_of_record\n"
    parsed = parse_lcov(text)
    assert parsed["src/demo/app.ts"][2] == (1, 1)
    assert parsed["src/demo/app.ts"].branches[3] == (1, 2)
    bundle = CoverageBundle(lcov=parsed)
    scored = function(
        path="src/demo/app.ts",
        language="typescript",
        start_line=2,
        end_line=3,
        namespace="demo.app",
    )
    assert bundle.percent_for(scored) == 50.0


def test_a_branchless_span_keeps_line_coverage():
    text = "SF:src/demo/app.ts\nDA:2,1\nDA:3,0\nBRDA:8,0,0,1\nBRDA:8,0,1,0\nend_of_record\n"
    bundle = CoverageBundle(lcov=parse_lcov(text))
    scored = function(path="src/demo/app.ts", language="typescript", start_line=2, end_line=3)
    assert bundle.percent_for(scored) == 50.0


def test_go_profile_matches_crap4go_statement_ranges():
    profile = parse_go_profile(
        "mode: set\ngithub.com/acme/demo/board.go:4.1,6.2 2 1\ngithub.com/acme/demo/board.go:8.1,9.2 1 0\n"
    )
    assert go_percent(profile, "board.go", 4, 6) == 100.0
    assert go_percent(profile, "board.go", 8, 9) == 0.0
    assert go_percent(profile, "other.go", 1, 3) is None


def test_jacoco_instruction_coverage_joins_on_class_and_method():
    xml = """<?xml version="1.0"?>
    <report>
      <package>
        <class name="demo/pkg/Board">
          <method name="place" line="4">
            <counter type="INSTRUCTION" missed="1" covered="3"/>
          </method>
        </class>
        <class name="demo/pkg/Board$Inner">
          <method name="tick" line="9">
            <counter type="INSTRUCTION" missed="0" covered="2"/>
          </method>
        </class>
      </package>
    </report>
    """
    bundle = CoverageBundle(jacoco=parse_jacoco_index(xml))
    outer = function(
        name="place",
        namespace="demo.pkg.Board",
        language="java",
        jacoco_class="demo.pkg.Board",
        start_line=4,
        path="src/demo/pkg/Board.java",
    )
    inner = function(
        name="tick",
        namespace="demo.pkg.Board.Inner",
        language="java",
        jacoco_class="demo.pkg.Board$Inner",
        start_line=9,
        path="src/demo/pkg/Board.java",
    )
    assert bundle.percent_for(outer) == 75.0
    assert bundle.percent_for(inner) == 100.0


def test_jacoco_skips_methods_without_an_instruction_counter():
    xml = """<report>
      <class name="demo/pkg/Board">
        <method name="skip" line="2">
          <counter type="LINE" missed="1" covered="0"/>
        </method>
        <method name="bad" line="nope">
          <counter type="INSTRUCTION" missed="1" covered="1"/>
        </method>
        <counter type="INSTRUCTION" missed="0" covered="1"/>
      </class>
    </report>"""
    found = parse_jacoco_index(xml)
    assert list(found) == ["demo.pkg.Board#bad"]
    assert found["demo.pkg.Board#bad"][0].line == 0


def test_missing_go_profile_is_na():
    assert go_percent(None, "board.go", 1, 3) is None


def test_load_bundle_merges_each_report(tmp_path):
    lcov = tmp_path / "target" / "coverage" / "lcov.info"
    lcov.parent.mkdir(parents=True)
    lcov.write_text("SF:src/demo/core.clj\nDA:3,1\nDA:4,0\nend_of_record\n", encoding="utf-8")
    go = tmp_path / "target" / "coverage" / "go" / "coverage.out"
    go.parent.mkdir(parents=True)
    go.write_text("mode: set\nboard.go:1.1,2.2 1 1\n", encoding="utf-8")
    jacoco = tmp_path / "target" / "site" / "jacoco" / "jacoco.xml"
    jacoco.parent.mkdir(parents=True)
    jacoco.write_text(
        '<report><class name="demo/Board"><method name="place" line="4">'
        '<counter type="INSTRUCTION" missed="0" covered="1"/></method></class></report>',
        encoding="utf-8",
    )
    html = tmp_path / "target" / "coverage" / "src" / "demo" / "core.clj.html"
    html.parent.mkdir(parents=True)
    html.write_text(
        '<span title="1 out of 2 forms covered">   4&nbsp;&nbsp;(if x 1)</span>',
        encoding="utf-8",
    )
    (tmp_path / "target" / "coverage" / "index.html").write_text("<html></html>", encoding="utf-8")
    bundle = load_bundle(tmp_path)
    assert bundle.percent_for(function(start_line=3, end_line=4)) == 50.0
    assert bundle.go_profile is not None
    assert bundle.jacoco is not None


def test_combined_records_keep_the_line_and_branch_shapes(tmp_path):
    report = tmp_path / "coverage" / "lcov.info"
    report.parent.mkdir(parents=True)
    report.write_text(
        "SF:src/app.ts\nDA:2,1\nDA:3,0\nBRDA:3,0,0,1\nBRDA:3,0,1,0\nend_of_record\n"
        "SF:src/app.ts\nDA:2,0\nDA:3,4\nBRDA:3,0,0,0\nBRDA:3,0,1,2\nend_of_record\n",
        encoding="utf-8",
    )
    record = load_bundle(tmp_path).lcov["src/app.ts"]
    assert dict(record) == {2: (1, 1), 3: (1, 1)}
    assert record.branches == {3: (2, 2)}


def test_load_bundle_with_only_a_root_reads_every_report_on_disk_as_written(tmp_path):
    """mutator and --use-existing-coverage call `load_bundle(root)`: every report, `SF:` kept as written."""

    absolute = (tmp_path / "src" / "lib.rs").resolve().as_posix()
    files = {
        "coverage/lcov.info": "SF:src/lib.rs\nDA:5,1\nend_of_record\n",
        "target/coverage/rust/lcov.info": f"SF:{absolute}\nDA:1,1\nend_of_record\n",
        "coverage.out": "mode: set\nexample.com/clock/clock.go:3.17,5.2 1 1\n",
        "a/b/target/site/jacoco/jacoco.xml": (
            '<report><class name="demo/Clock"><method name="tick" line="4">'
            '<counter type="INSTRUCTION" missed="0" covered="1"/></method></class></report>'
        ),
    }
    for relative, text in files.items():
        path = tmp_path / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    bundle = load_bundle(tmp_path)
    assert {key: dict(lines) for key, lines in bundle.lcov.items()} == {
        "src/lib.rs": {5: (1, 1)},
        absolute: {1: (1, 1)},
    }
    assert list(bundle.go_profile) == ["example.com/clock/clock.go"]
    assert list(bundle.jacoco) == ["demo.Clock#tick"]


def test_a_listed_report_resolves_a_relative_source_against_its_module(tmp_path):
    report = tmp_path / "target" / "coverage" / "python" / "one" / "lcov.info"
    report.parent.mkdir(parents=True)
    report.write_text(
        "SF:src/core.py\nDA:1,1\nend_of_record\nSF:/elsewhere/x.py\nDA:2,1\nend_of_record\n",
        encoding="utf-8",
    )
    bundle = load_bundle(tmp_path, [Report(report, tmp_path / "one")])
    assert sorted(bundle.lcov) == sorted(
        [(tmp_path / "one" / "src" / "core.py").resolve().as_posix(), "/elsewhere/x.py"]
    )


# Two crates with the same src/lib.rs layout. The first function is on lines
# 1-3 and the second on lines 5-7; the LCOV hits say which one a test called.
TWO_FUNCTIONS = "pub fn {0}() -> i32 {{\n    1\n}}\n\npub fn {1}() -> i32 {{\n    2\n}}\n"


def _crate(folder, first, second, hit_first):
    source = folder / "src" / "lib.rs"
    source.parent.mkdir(parents=True)
    source.write_text(TWO_FUNCTIONS.format(first, second), encoding="utf-8")
    hits = [(line, int((line < 4) == hit_first)) for line in (1, 2, 3, 5, 6, 7)]
    record = "".join(f"DA:{line},{hit}\n" for line, hit in hits)
    return source, f"SF:{source.resolve().as_posix()}\n{record}end_of_record\n"


@pytest.mark.parametrize("layout", ["run-from-a-member-crate", "report-names-a-sibling-crate"])
def test_a_source_is_matched_to_its_report_under_the_root_not_the_current_folder(
    tmp_path, monkeypatch, layout
):
    """#31: cargo-llvm-cov's absolute SF: keys match a source by its path under --root.

    run-from-a-member-crate: the workspace root is the package clock, and the
    user stands in its member crate gears/, whose src/lib.rs would be gears'
    own key if resolved against the current folder.
    report-names-a-sibling-crate: `cargo llvm-cov --workspace` in clock/ also
    names its sibling gears/src/lib.rs at the same depth; only clock is scored.
    """

    workspace = tmp_path / "ws"
    if layout == "run-from-a-member-crate":
        root, gears, here = workspace, workspace / "gears", workspace / "gears"
    else:
        root, gears, here = workspace / "clock", workspace / "gears", workspace
    clock_source, clock_record = _crate(root, "tick", "tock", hit_first=True)
    gears_source, gears_record = _crate(gears, "idle", "spin", hit_first=False)
    report = root / "target" / "coverage" / "rust" / "lcov.info"
    report.parent.mkdir(parents=True)
    report.write_text(clock_record + gears_record, encoding="utf-8")
    scored = [clock_source, gears_source] if gears.is_relative_to(root) else [clock_source]
    monkeypatch.chdir(here)

    entries = analyze_files(scored, root, load_bundle(root, [Report(report, root)]))

    want = {"tick": 100.0, "tock": 0.0}
    if len(scored) == 2:
        want |= {"idle": 0.0, "spin": 100.0}
    assert {entry.name: entry.coverage for entry in entries} == want


def test_without_a_root_a_source_has_no_absolute_candidate():
    """A bundle that was never bound to a root doesn't guess one: `pkg/src/lib.rs` doesn't take `pkg/lib.rs`."""

    bundle = CoverageBundle(lcov={"pkg/lib.rs": {1: (1, 1)}})
    assert bundle.percent_for(function(path="pkg/src/lib.rs", start_line=1, end_line=1)) is None


def test_coverlets_numbered_report_is_read_as_lcov(tmp_path):
    """#271: coverlet.MTP names its LCOV file `coverage.<number>.info`, from the run's time."""

    source = (tmp_path / "src" / "Clock" / "Ticker.cs").resolve().as_posix()
    folder = tmp_path / "target" / "coverage" / "csharp"
    folder.mkdir(parents=True)
    report = folder / "coverage.131026234826733.info"
    report.write_text(f"SF:{source}\nDA:3,1\nBRDA:3,0,0,1\nBRDA:3,0,1,0\nend_of_record\n", encoding="utf-8")
    (folder / "coverage.old.info").write_text(
        f"SF:{source}\nDA:3,1\nBRDA:3,0,0,1\nBRDA:3,0,1,1\nend_of_record\n", encoding="utf-8"
    )
    tick = function(
        name="Tick", namespace="Demo.Clock.Ticker", path="src/Clock/Ticker.cs", language="csharp", end_line=4
    )
    for bundle in (load_bundle(tmp_path, [Report(report, tmp_path)]), load_bundle(tmp_path)):
        bundle.bind_sources([tick.path], tmp_path)
        assert bundle.percent_for(tick) == 50.0


def test_load_bundle_infers_module_from_crapper_lcov_layout(tmp_path):
    """#30: on-disk LCOV under target/coverage/<language>/<module>/ resolves relative SF: when source exists."""

    for source in (
        "one/src/core.py",
        "packages/two/src/core.py",
        "src/core.py",
        "svc/src/Clock.cs",
    ):
        path = tmp_path / source
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("", encoding="utf-8")
    files = {
        "target/coverage/python/one/lcov.info": (
            "SF:src/core.py\nDA:1,1\nend_of_record\n"
            "SF:core.py\nDA:5,1\nend_of_record\n"
            "SF:/abs/other.py\nDA:2,1\nend_of_record\n"
            "SF:src/missing.py\nDA:6,1\nend_of_record\n"
        ),
        "target/coverage/python/packages/two/lcov.info": "SF:src/core.py\nDA:1,0\nend_of_record\n",
        "target/coverage/python/lcov.info": "SF:src/core.py\nDA:3,1\nend_of_record\n",
        "target/coverage/csharp/svc/coverage.1001.info": "SF:src/Clock.cs\nDA:4,1\nend_of_record\n",
    }
    for relative, text in files.items():
        path = tmp_path / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")

    bundle = load_bundle(tmp_path)
    assert {key: dict(lines) for key, lines in bundle.lcov.items()} == {
        (tmp_path / "one" / "src" / "core.py").resolve().as_posix(): {1: (1, 1), 5: (1, 1)},
        "/abs/other.py": {2: (1, 1)},
        "src/missing.py": {6: (1, 1)},
        (tmp_path / "packages" / "two" / "src" / "core.py").resolve().as_posix(): {1: (0, 1)},
        (tmp_path / "src" / "core.py").resolve().as_posix(): {3: (1, 1)},
        (tmp_path / "svc" / "src" / "Clock.cs").resolve().as_posix(): {4: (1, 1)},
    }


def test_load_bundle_falls_back_to_root_for_split_labels_and_keeps_unmatched_as_written(tmp_path):
    """F1/F3/F4: split labels (existing or not) fall back to root when source exists; unmatched root SF stays as written."""

    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "core.py").write_text("", encoding="utf-8")
    (tmp_path / "tests").mkdir()
    (tmp_path / "pkg" / "src").mkdir(parents=True)
    (tmp_path / "pkg" / "src" / "sub.py").write_text("", encoding="utf-8")
    files = {
        "target/coverage/python/lcov.info": (
            "SF:src/core.py\nDA:1,1\nend_of_record\nSF:src/sub.py\nDA:2,1\nend_of_record\n"
        ),
        "target/coverage/python/unit/lcov.info": "SF:src/core.py\nDA:3,1\nend_of_record\n",
        "target/coverage/python/tests/lcov.info": "SF:core.py\nDA:4,1\nend_of_record\n",
    }
    for relative, text in files.items():
        path = tmp_path / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")

    bundle = load_bundle(tmp_path)
    assert {key: dict(lines) for key, lines in bundle.lcov.items()} == {
        (tmp_path / "src" / "core.py").resolve().as_posix(): {1: (1, 1), 3: (1, 1), 4: (1, 1)},
        "src/sub.py": {2: (1, 1)},
    }


def test_load_bundle_handles_symlinked_target_directory(tmp_path):
    """F2: a symlinked target/ directory still matches target/coverage/<language>/<module>/ logically."""

    project = tmp_path / "project"
    output = tmp_path / "output"
    for pkg in ("one", "two"):
        (project / pkg / "src").mkdir(parents=True)
        (project / pkg / "src" / "core.py").write_text("", encoding="utf-8")
        (output / "coverage" / "python" / pkg).mkdir(parents=True)
    (project / "target").symlink_to(output)
    (output / "coverage" / "python" / "one" / "lcov.info").write_text(
        "SF:src/core.py\nDA:1,1\nend_of_record\n", encoding="utf-8"
    )
    (output / "coverage" / "python" / "two" / "lcov.info").write_text(
        "SF:src/core.py\nDA:1,0\nend_of_record\n", encoding="utf-8"
    )

    bundle = load_bundle(project)
    assert {key: dict(lines) for key, lines in bundle.lcov.items()} == {
        (project / "one" / "src" / "core.py").resolve().as_posix(): {1: (1, 1)},
        (project / "two" / "src" / "core.py").resolve().as_posix(): {1: (0, 1)},
    }


def test_load_bundle_keeps_non_layout_and_non_directory_reports_unrebased(tmp_path):
    """Boundary: outside target/coverage/<language>/, missing dirs, and file collisions keep SF: as written."""

    (tmp_path / "one").mkdir()
    (tmp_path / "notes").write_text("regular file, not a directory\n", encoding="utf-8")
    files = {
        "coverage/one/lcov.info": "SF:src/a.py\nDA:1,1\nend_of_record\n",
        "target/coverage/lcov.info": "SF:src/b.clj\nDA:1,1\nend_of_record\n",
        "target/coverage/python/unit/lcov.info": "SF:src/c.py\nDA:1,1\nend_of_record\n",
        "target/coverage/python/notes/lcov.info": "SF:src/d.py\nDA:1,1\nend_of_record\n",
    }
    for relative, text in files.items():
        path = tmp_path / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")

    bundle = load_bundle(tmp_path)
    assert {key: dict(lines) for key, lines in bundle.lcov.items()} == {
        "src/a.py": {1: (1, 1)},
        "src/b.clj": {1: (1, 1)},
        "src/c.py": {1: (1, 1)},
        "src/d.py": {1: (1, 1)},
    }


def test_lcov_unions_exact_and_reverse_keys_with_branches(tmp_path):
    """N1: rewritten absolute and as-written relative LCOV keys union lines and BRDA arms, without breaking isolation."""

    root_abs = (tmp_path / "src" / "core.py").resolve().as_posix()
    lcov = parse_lcov(
        f"SF:{root_abs}\nDA:1,1\nDA:2,1\nDA:5,0\nDA:6,0\nBRDA:2,0,0,1\nBRDA:2,0,1,-\nend_of_record\n"
        "SF:src/core.py\nDA:1,0\nDA:2,0\nDA:5,1\nDA:6,1\nBRDA:2,0,0,-\nBRDA:2,0,1,1\nend_of_record\n"
    )
    bundle = CoverageBundle(lcov=lcov)
    bundle.bind_sources(["src/core.py"], tmp_path)
    tick = function(name="tick", path="src/core.py", language="python", start_line=1, end_line=2)
    tock = function(name="tock", path="src/core.py", language="python", start_line=5, end_line=6)
    assert bundle.percent_for(tick) == 100.0
    assert bundle.percent_for(tock) == 100.0

    # m2: exact <root>/pkg/src/core.py unions with unique reverse suffix src/core.py when bound.
    pkg_abs = (tmp_path / "pkg" / "src" / "core.py").resolve().as_posix()
    pkg_lcov = parse_lcov(
        f"SF:{pkg_abs}\nDA:1,1\nDA:2,1\nDA:5,0\nDA:6,0\nend_of_record\n"
        "SF:src/core.py\nDA:1,0\nDA:2,0\nDA:5,1\nDA:6,1\nend_of_record\n"
    )
    pkg_tick = function(name="tick", path="pkg/src/core.py", language="python", start_line=1, end_line=2)
    pkg_tock = function(name="tock", path="pkg/src/core.py", language="python", start_line=5, end_line=6)
    pkg_bundle = CoverageBundle(lcov=pkg_lcov)
    pkg_bundle.bind_sources(["pkg/src/core.py"], tmp_path)
    assert pkg_bundle.percent_for(pkg_tick) == 100.0
    assert pkg_bundle.percent_for(pkg_tock) == 100.0

    # Two-package isolation: ambiguous src/core.py is not merged when another package also ends with it.
    two_bundle = CoverageBundle(lcov=pkg_lcov)
    two_bundle.bind_sources(["pkg/src/core.py", "other/src/core.py"], tmp_path)
    other_tock = function(name="tock", path="other/src/core.py", language="python", start_line=5, end_line=6)
    assert two_bundle.percent_for(pkg_tick) == 100.0
    assert two_bundle.percent_for(pkg_tock) == 0.0
    assert two_bundle.percent_for(other_tock) is None

    # Unbound bundle: without bind_sources, exact match does not absorb reverse suffix.
    unbound = CoverageBundle(lcov=pkg_lcov, root=tmp_path)
    assert unbound.percent_for(pkg_tick) == 100.0
    assert unbound.percent_for(pkg_tock) == 0.0


def test_lcov_does_not_leak_no_src_twin_or_root_file_reverse_suffix(tmp_path):
    """R1 & R2: direct exact matches do not union no_src twins, and reverse suffix skips existing root files."""

    # R1: root core.py (covered) + src/core.py (uncovered) with both relative and absolute keys.
    root_twin_abs = (tmp_path / "core.py").resolve().as_posix()
    src_twin_abs = (tmp_path / "src" / "core.py").resolve().as_posix()
    for lcov_text in (
        "SF:core.py\nDA:1,1\nDA:2,1\nend_of_record\nSF:src/core.py\nDA:1,0\nDA:2,0\nend_of_record\n",
        f"SF:{root_twin_abs}\nDA:1,1\nDA:2,1\nend_of_record\nSF:{src_twin_abs}\nDA:1,0\nDA:2,0\nend_of_record\n",
    ):
        bundle = CoverageBundle(lcov=parse_lcov(lcov_text))
        bundle.bind_sources(["core.py", "src/core.py"], tmp_path)
        left = function(name="left", path="core.py", language="python", start_line=1, end_line=2)
        right = function(name="right", path="src/core.py", language="python", start_line=1, end_line=2)
        assert bundle.percent_for(left) == 100.0
        assert bundle.percent_for(right) == 0.0

    # R1 in a package: pkg/core.py (covered) + pkg/src/core.py (uncovered).
    pkg_twin_abs = (tmp_path / "pkg" / "core.py").resolve().as_posix()
    pkg_src_abs = (tmp_path / "pkg" / "src" / "core.py").resolve().as_posix()
    pkg_bundle = CoverageBundle(
        lcov=parse_lcov(
            f"SF:{pkg_twin_abs}\nDA:1,1\nDA:2,1\nend_of_record\n"
            f"SF:{pkg_src_abs}\nDA:1,0\nDA:2,0\nend_of_record\n"
        )
    )
    pkg_bundle.bind_sources(["pkg/core.py", "pkg/src/core.py"], tmp_path)
    pkg_left = function(name="left", path="pkg/core.py", language="python", start_line=1, end_line=2)
    pkg_right = function(name="right", path="pkg/src/core.py", language="python", start_line=1, end_line=2)
    assert pkg_bundle.percent_for(pkg_left) == 100.0
    assert pkg_bundle.percent_for(pkg_right) == 0.0

    # Fallback still works when only the src/-stripped key exists.
    stripped_only = CoverageBundle(lcov=parse_lcov("SF:core.py\nDA:1,1\nDA:2,1\nend_of_record\n"))
    stripped_only.bind_sources(["src/core.py"], tmp_path)
    only_src = function(name="right", path="src/core.py", language="python", start_line=1, end_line=2)
    assert stripped_only.percent_for(only_src) == 100.0

    # R2: filtered to one/src/core.py; outside-layout SF:src/core.py names an existing root file, so skip union.
    (tmp_path / "src").mkdir(parents=True)
    (tmp_path / "src" / "core.py").write_text("def root_fn():\n    return 1\n", encoding="utf-8")
    (tmp_path / "one" / "src").mkdir(parents=True)
    (tmp_path / "one" / "src" / "core.py").write_text("def tock():\n    return 2\n", encoding="utf-8")
    one_abs = (tmp_path / "one" / "src" / "core.py").resolve().as_posix()
    filtered_bundle = CoverageBundle(
        lcov=parse_lcov(
            f"SF:{one_abs}\nDA:1,0\nDA:2,0\nend_of_record\n"
            "SF:src/core.py\nDA:1,1\nDA:2,1\nend_of_record\n"
        )
    )
    filtered_bundle.bind_sources(["one/src/core.py"], tmp_path)
    one_tock = function(name="tock", path="one/src/core.py", language="python", start_line=1, end_line=2)
    assert filtered_bundle.percent_for(one_tock) == 0.0


def test_lcov_unions_src_stripped_and_slash_src_root_without_self_collision(tmp_path):
    """S1 & G1: own stripped aliases do not block reverse-suffix union, and /src/ in root is never stripped."""

    # S1: checkout root path contains /src/ with a flat sub-package.
    proj = tmp_path / "src" / "proj"
    pkg_abs = (proj / "pkg" / "core.py").resolve().as_posix()
    s1_lcov = parse_lcov(
        f"SF:{pkg_abs}\nDA:1,1\nDA:2,1\nDA:5,0\nDA:6,0\nend_of_record\n"
        "SF:core.py\nDA:1,0\nDA:2,0\nDA:5,1\nDA:6,1\nend_of_record\n"
    )
    s1_bundle = CoverageBundle(lcov=s1_lcov)
    s1_bundle.bind_sources(["pkg/core.py"], proj)
    s1_tick = function(name="tick", path="pkg/core.py", language="python", start_line=1, end_line=2)
    s1_tock = function(name="tock", path="pkg/core.py", language="python", start_line=5, end_line=6)
    assert s1_bundle.percent_for(s1_tick) == 100.0
    assert s1_bundle.percent_for(s1_tock) == 100.0

    # G1 (c1 & c2): mixed rewritten absolute + outside-layout src/-stripped SF:core.py union.
    for rel_path in ("src/core.py", "pkg/src/core.py"):
        file_abs = (tmp_path / rel_path).resolve().as_posix()
        g1_lcov = parse_lcov(
            f"SF:{file_abs}\nDA:1,1\nDA:2,1\nDA:5,0\nDA:6,0\nend_of_record\n"
            "SF:core.py\nDA:1,0\nDA:2,0\nDA:5,1\nDA:6,1\nend_of_record\n"
        )
        g1_bundle = CoverageBundle(lcov=g1_lcov)
        g1_bundle.bind_sources([rel_path], tmp_path)
        tick = function(name="tick", path=rel_path, language="python", start_line=1, end_line=2)
        tock = function(name="tock", path=rel_path, language="python", start_line=5, end_line=6)
        assert g1_bundle.percent_for(tick) == 100.0
        assert g1_bundle.percent_for(tock) == 100.0

    # Two-package isolation: ambiguous SF:core.py is not absorbed when another source ends with core.py.
    pkg_src_abs = (tmp_path / "pkg" / "src" / "core.py").resolve().as_posix()
    ambiguous = CoverageBundle(
        lcov=parse_lcov(
            f"SF:{pkg_src_abs}\nDA:1,1\nDA:2,1\nDA:5,0\nDA:6,0\nend_of_record\n"
            "SF:core.py\nDA:1,0\nDA:2,0\nDA:5,1\nDA:6,1\nend_of_record\n"
        )
    )
    ambiguous.bind_sources(["pkg/src/core.py", "other/src/core.py"], tmp_path)
    pkg_tick = function(name="tick", path="pkg/src/core.py", language="python", start_line=1, end_line=2)
    pkg_tock = function(name="tock", path="pkg/src/core.py", language="python", start_line=5, end_line=6)
    assert ambiguous.percent_for(pkg_tick) == 100.0
    assert ambiguous.percent_for(pkg_tock) == 0.0

    # R1 with root=None: distinct bound core.py still prevents SF:core.py from leaking into src/core.py.
    no_root = CoverageBundle(
        lcov=parse_lcov(
            "SF:core.py\nDA:1,1\nDA:2,1\nend_of_record\n"
            "SF:src/core.py\nDA:1,0\nDA:2,0\nend_of_record\n"
        )
    )
    no_root.bind_sources(["core.py", "src/core.py"], None)
    left = function(name="left", path="core.py", language="python", start_line=1, end_line=2)
    right = function(name="right", path="src/core.py", language="python", start_line=1, end_line=2)
    assert no_root.percent_for(left) == 100.0
    assert no_root.percent_for(right) == 0.0


def test_lcov_stripped_alias_ignores_symlink_and_twin_alias_keeps_reverse_union(tmp_path):
    """G5-1 & T1: synthetic no_src alias is lexical, and sibling twin alias does not block reverse union."""

    # G5-1: symlink core.py -> other.py does not make src/core.py inherit other.py's record.
    (tmp_path / "other.py").write_text("", encoding="utf-8")
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "core.py").write_text("", encoding="utf-8")
    (tmp_path / "core.py").symlink_to("other.py")
    other_abs = (tmp_path / "other.py").resolve().as_posix()
    sym_bundle = CoverageBundle(lcov=parse_lcov(f"SF:{other_abs}\nDA:1,1\nDA:2,1\nend_of_record\n"))
    sym_bundle.bind_sources(["other.py", "src/core.py"], tmp_path)
    assert sym_bundle.percent_for(function(name="left", path="other.py", language="python", start_line=1, end_line=2)) == 100.0
    assert sym_bundle.percent_for(function(name="right", path="src/core.py", language="python", start_line=1, end_line=2)) is None

    # T1: sibling one/pkg/src/core.py's stripped alias does not block one/pkg/core.py's reverse union.
    pkg_abs = (tmp_path / "one" / "pkg" / "core.py").resolve().as_posix()
    twin_abs = (tmp_path / "one" / "pkg" / "src" / "core.py").resolve().as_posix()
    t1_bundle = CoverageBundle(
        lcov=parse_lcov(
            f"SF:{pkg_abs}\nDA:1,1\nDA:2,1\nDA:5,0\nDA:6,0\nend_of_record\n"
            f"SF:{twin_abs}\nDA:1,0\nDA:2,0\nend_of_record\n"
            "SF:pkg/core.py\nDA:1,0\nDA:2,0\nDA:5,1\nDA:6,1\nend_of_record\n"
        )
    )
    t1_bundle.bind_sources(["one/pkg/core.py", "one/pkg/src/core.py"], tmp_path)
    assert t1_bundle.percent_for(function(name="tick", path="one/pkg/core.py", language="python", start_line=1, end_line=2)) == 100.0
    assert t1_bundle.percent_for(function(name="tock", path="one/pkg/core.py", language="python", start_line=5, end_line=6)) == 100.0
    assert t1_bundle.percent_for(function(name="other", path="one/pkg/src/core.py", language="python", start_line=1, end_line=2)) == 0.0
