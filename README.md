# crapper

CRAP scores for Clojure, Java, Go, TypeScript, Rust, Python, and C#. One run detects the language of each source file, applies that language's complexity and coverage rules, and writes the snapshot [uml-viewer](https://github.com/unclebob/uml-viewer) already reads.

The formula is the one from [crap4clj](https://github.com/unclebob/crap4clj), [crap4java](https://github.com/unclebob/crap4java), and [crap4go](https://github.com/unclebob/crap4go):

```text
CRAP = CC² × (1 − coverage)³ + CC
```

`CC` is cyclomatic complexity. `coverage` is the fraction of the function exercised by tests. A score of 1–5 is low risk, 5–30 is worth a look, and 30+ is complex and under-tested.

## Run

```bash
./crapper
```

The first run creates `.venv` and installs the tool. On Windows, run `crapper.cmd`. It makes `.venv` with `py -3`, or `python` when the `py` launcher is missing, and runs `.venv\Scripts\python.exe` in Python's UTF-8 mode, so output sent to a file or a pipe can hold the help's `−` and any name outside the Windows code page. It treats `.venv` as made once it imports crapper, so an install cut short is made again on the next run, and a failed install removes `.venv` when that run made it. From a project root it walks the tree, skips `test`, `spec`, `vendor`, `node_modules`, and `target`, and writes two results:

- a table on stdout, worst score first
- `.metrics/crap.edn`, replaced on every successful analysis

```bash
./crapper --no-coverage                  # complexity only; coverage is N/A
./crapper --use-existing-coverage        # read reports already on disk
./crapper src/demo/core.clj src/ui       # these files and trees
./crapper --changed                      # git additions and edits
./crapper --changed-since main           # committed changes since main, function-level
./crapper --changed-since main --format json --threshold 30
./crapper combat                         # path fragment, same idea as crap4clj
./crapper --threshold 30                 # exit 2 when the worst score is higher
./crapper --format json                  # machine-readable JSON on stdout
```

## Snapshot

`.metrics/crap.edn` has the same shape crap4clj writes:

```clojure
{:entries [{:name "place"
            :namespace "demo.Board"
            :complexity 3
            :coverage 75.0
            :crap 3.1}]}
```

uml-viewer groups entries by `:namespace` and joins each operation on `:name`. `nil` coverage is what `--no-coverage` writes: complexity only, and CRAP is `nil` too. A function the coverage report does not mention scores 0%.

| Language | `:namespace` | `:name` |
| --- | --- | --- |
| Clojure | the `ns` | the `defn` / `defn-` name |
| Java | `package.Class`, or `package.Outer.Inner` | the method name |
| Go | the package import path, or `import/path.Receiver` | the function or method name |
| TypeScript | the dotted module path, or `module.Class` | the function or method name |
| Rust | `crate::module`, or `crate::module::Type` | the function or method name |
| Python | the dotted module path, or `module.Class` | the function or method name |
| C# | `Namespace.Class`, or `Namespace.Outer.Inner` | the method name; a constructor's is its class's |

Rename or move is a new entry. There is no identity matching across runs.

## Changed-since and JSON output

`--changed-since <commit>` measures committed source changes between `<commit>` and `HEAD`, distinct from `--changed` (working-tree `git status`). It respects `--root` and can be narrowed with `--source-root`, explicit paths, or path filters:

```bash
./crapper --changed-since main --threshold 30
./crapper --changed-since HEAD~1 src/App --format json
```

### Function classification

For each added, modified, or renamed non-test source file between `<commit>` and `HEAD`, crapper parses functions at `<commit>` and `HEAD` with the language parsers and compares exact `(namespace, name, owned source)` fingerprints:

- New and edited functions, methods, and constructors — including deletion-only edits inside a surviving body — classify as changed (`"changed": true`).
- Untouched siblings in the same file, line-number shifts, and pure file renames classify as unchanged (`"changed": false`). Deleted functions and deleted files have no current score.
- Overloads are matched by exact fingerprint multiplicity, so editing or inserting one overload leaves untouched overloads unchanged.
- Nested function and lambda ownership follows each parser: local functions and lambdas count inside their enclosing member, while separately scored nested entries (such as TypeScript inline Express route callbacks) are masked out of their enclosing function's owned source.

### Thresholds and preexisting violations

With `--changed-since`, `--threshold` gates only changed functions (`"changed": true`), exiting `2` when the worst changed score exceeds the threshold. Unchanged functions in the selected files remain scored and visible in a separate text section (with preexisting violations above `--threshold` noted without failing the exit code) and in JSON entries (`"changed": false`). `.metrics/crap.edn` keeps its existing shape for uml-viewer.

### JSON format

`--format json` writes a single JSON object to stdout in any mode, including empty results and threshold violations (exit `2`):

```json
{
  "base": "main",
  "base_commit": "0123456789abcdef...",
  "head_commit": "fedcba9876543210...",
  "threshold": 30.0,
  "threshold_exceeded": false,
  "entries": [
    {
      "path": "src/Service.cs",
      "language": "csharp",
      "namespace": "Demo.Service",
      "name": "Handle",
      "start_line": 20,
      "end_line": 24,
      "complexity": 2,
      "coverage": 100.0,
      "crap": 2.0,
      "changed": true
    }
  ]
}
```

Outside `--changed-since`, `base`, `base_commit`, `head_commit`, and each entry's `changed` field are `null`. When `--format json` is active, coverage subprocess stdout is redirected to stderr so verbose test runners never corrupt stdout JSON.

### Failure behavior

- Invalid Git commits, missing `HEAD`, or running outside a Git repository exit with Git's non-zero status and leave `.metrics/crap.edn` untouched.
- Uncommitted staged or unstaged changes to tracked source files in scope fail with exit `1` instead of silently scoring dirty working-tree content as committed `HEAD`. Commit or stash changes first, or use `--changed`.
- In `--changed-since` mode, failed coverage collection (a non-zero collector or `--coverage-command` exit, missing build file/tool, or no readable coverage report produced) exits `1` and leaves `.metrics/crap.edn` untouched rather than scoring 0% as a passing run. Use `--no-coverage` or `--use-existing-coverage` when you explicitly want to skip running coverage.

### Limitations

- Classification compares exact normalized source owned by each parsed member: formatting or comment changes inside a function body mark it changed, while edits outside functions (imports, fields, comments between functions) do not.
- Renaming a function or changing its enclosing type/namespace marks the member at `HEAD` as changed.
- `--changed-since <commit>` compares `<commit>` directly against `HEAD`; pass `$(git merge-base main HEAD)` if you want merge-base diffing against a diverged branch.
- File rename tracking uses Git's `-M` rename detection.

## What each language counts

Clojure follows crap4clj: `if` / `when` and their variants, `and`, `or`, `loop`, `catch`, and each clause of `cond`, `condp`, `case`, `cond->`, `cond->>`, `some->`, and `some->>`. Coverage prefers Cloverage's per-line form counts and falls back to LCOV.

Java follows crap4java: `if`, loops, `catch`, `?:`, each `switch` label, and `&&` / `||`. Constructors and methods inside anonymous classes are omitted. Coverage is JaCoCo's `INSTRUCTION` counter.

Go follows crap4go: `if`, `for`, `range`, each `switch` and `select` clause, and `&&` / `||`. Coverage is `go test -coverprofile`.

TypeScript, TSX, and JavaScript (`.js`, `.jsx`, `.mjs`, `.cjs`) use the same structural decisions as Java, including `&&` inside JSX, plus `??` and `?.`. Top-level functions, class methods, and top-level arrow functions are entries. An inline Express callback — `.get`, `.post`, `.put`, `.patch`, `.delete`, `.head`, `.options`, `.all`, `.use`, and `.route(path).get(...)` — is its own entry, named `GET /users`. A second callback on that same route is `GET /users#2`. Its decisions are not also charged to the enclosing function. Other nested callbacks stay inside the enclosing function. Coverage is LCOV. When the report has branch records (`BRDA`) inside a function, the score uses those branches; a function with no branches uses line hits. A `coverage` script is used as-is. A Vitest project runs `vitest --coverage` (installing `@vitest/coverage-v8` into `node_modules` when it is missing, without editing `package.json`). Other test scripts are wrapped in `c8`.

Rust counts `if`, loops, each `match` arm, `?`, and `&&` / `||`. Test code is skipped: `mod tests`, a function with a test attribute (`#[test]`, `#[tokio::test]` and other paths ending in `test`, `#[rstest]`, `#[test_case]`, `#[test_matrix]`, `#[proptest]`, `#[property_test]`, `#[wasm_bindgen_test]`, `#[quickcheck]`), and anything under `#[cfg(test)]`, including a `mod`, an `impl`, a file that starts `#![cfg(test)]`, and a `cfg(all(...))` that includes `test`. A module declared with `mod x;` whose body is in its own file follows the same rules: crapper follows `mod` declarations, including `#[path]`, from `src/lib.rs`, `src/main.rs`, and `src/bin/`, and skips a file those roots reach only through test code. A bare `mod tests;` is skipped by its name, though rustc compiles it in a normal build. Coverage is LCOV from `cargo llvm-cov` or `cargo tarpaulin`, run in the nearest directory that contains `Cargo.toml`. When neither tool is installed, the run installs `cargo-llvm-cov`.

C# counts Java's decisions (`if`, loops, `catch`, `?:`, each `case` and `default` label, `&&` and `||`), plus each switch-expression arm, `??`, and `?.`. A `when` guard and the `and` and `or` patterns don't count. Methods and constructors with a body are entries, and local functions and lambdas stay inside the member that holds them. A file in a test project isn't scored. A test project's folder name has a `Test` or `Tests` part, or ends in `Tests` (`App.Tests`, `App.Test.Unit`, `App.IntegrationTests`), with that case. Or its `.csproj` sets `IsTestProject`, uses `MSTest.Sdk` as its SDK, or references `Microsoft.NET.Test.Sdk`, `NUnit`, `xunit`, `xunit.v3`, `MSTest`, or `MSTest.TestFramework`. A name ending in `Test` isn't enough, since `Stryker.TestRunner.VsTest` is production code, and neither is a reference to `Microsoft.Testing.Platform`, which a test runner uses as a library. Nor is a file under the project's `bin/` or `obj/`, which hold build output. Coverage is LCOV from coverlet.MTP, through one `dotnet test` in the project root, so each test project needs a `coverlet.MTP` package reference, and `global.json` needs `"test": {"runner": "Microsoft.Testing.Platform"}`. Without that runner, `dotnet test` rejects `--coverlet`, and C# scores 0%.

Python counts `if`, `elif`, `for`, `while`, `except`, each `match` case, a comprehension filter, a conditional expression, and each `and` / `or`. Nested functions stay inside the enclosing function. Coverage is LCOV from `coverage.py`, running pytest when the project uses it and `unittest` otherwise. It measures each top-level folder that holds a source file, and the project folder itself (`--source=.`) when a source file sits there or a folder name holds a comma, so a flat project's test files show up in `lcov.info` too. `coverage` and `pytest` are installed into the project's interpreter when they are missing.

## Coverage commands

By default a run deletes the previous report for each language it is about to measure and regenerates it:

| Language | Command | Report |
| --- | --- | --- |
| Clojure | `clj -M:cov --lcov` (needs `deps.edn` or `bb.edn`) | `target/coverage/` |
| Java | JaCoCo Maven plugin `0.8.12` in each module with `pom.xml` | `target/site/jacoco/jacoco.xml` |
| Go | `go test ./... -coverprofile=...` | `target/coverage/go/coverage.out` |
| TypeScript | `npm run coverage`, or Vitest `--coverage`, or `npx c8 ... npm test`, per package | the package's `coverage/**/lcov.info` or `target/coverage/typescript/lcov.info` |
| Rust | `cargo llvm-cov` or `cargo tarpaulin`, per Cargo package | `target/coverage/rust/lcov.info` |
| Python | `coverage run` with pytest or unittest, then `coverage lcov` | `target/coverage/python/lcov.info` |
| C# | `dotnet test --coverlet --coverlet-output-format lcov --results-directory target/coverage/csharp`, once in the project root | `target/coverage/csharp/coverage.<number>.info` |

A default run reads only the reports these commands wrote in this run. Another report on disk, such as a hand-made root `coverage.out` or a leftover `coverage/lcov.info` in a Rust package, is ignored and left in place. A relative `SF:` path in a report resolves against the module that wrote it (the Cargo package, Python project, or npm package), so two packages that both say `SF:src/core.py` keep their own coverage. A source file matches an absolute `SF:` path by its path under the project root (`--root`), whichever folder crapper runs from. `--use-existing-coverage` and `--coverage-command` read every report in the usual places, with paths as written.

A missing tool, or a failed run that writes no report, scores that language at 0%. A failed run that still writes a report, such as a Go profile after a failing test, has that report read, and crapper warns that the run failed and names the report. Either way crapper still writes the snapshot. A program that calls `crapper.runners.collect_coverage` gets each report's run status as `Report.code`, which is 0 when the run succeeded. Pass `--coverage-command` to replace those defaults with one command of your own. `--no-coverage` is the run that leaves coverage and CRAP as N/A.

LCOV records that name the same source path combine, whether they sit in one report or in several. A line counts as hit when any record hits it. A branch (`BRDA` line, block, and branch) counts as taken when any record took it. So a command that writes unit-test and integration-test coverage as two `lcov.info` files under `target/coverage/rust/` scores the union of both.

## Development

```bash
python3 -m venv .venv
.venv/bin/pip install -e '.[dev]'
.venv/bin/pytest
```
