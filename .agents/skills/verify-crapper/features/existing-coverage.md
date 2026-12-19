# Score with existing coverage

`crapper --use-existing-coverage` reads the coverage reports already on disk and runs no coverage command. Nothing on disk is deleted. For an LCOV report inside crapper's own layout (`target/coverage/<language>/<module folder>/lcov.info` or `coverage.<number>.info`, where `<language>` is `python`, `typescript`, `rust`, or `csharp`), a relative `SF:` path resolves against `<root>/<module folder>` when that source file exists there (or falls back to `--root` for split label folders when the file exists at `--root`). Reports outside that layout (such as `coverage/lcov.info` or Clojure's `target/coverage/lcov.info`) or whose source file matches neither keep `SF:` as written.

## Sub-features

- `existing-read` scores a function from a report an earlier run left.
- `existing-keep` leaves that report in place.
- `existing-two-packages` scores two Python packages with the same relative `SF:src/core.py` independently from `target/coverage/python/{one,two}/lcov.info` (#30).
- `existing-split-relative` merges two relative-`SF:` reports placed under non-existent label folders (`target/coverage/python/unit/lcov.info` and `integration/lcov.info`).

## How to get to it (user POV)

- Run `crapper --use-existing-coverage` from the project root.

## Driving it with verify-crapper

Preconditions:

- `$vc doctor` prints `doctor: ok`.
- `T` is the transcript path for the feature.

- **existing-read.** `project=$($vc project typescript-failing)` and `$vc stale "$project" coverage/lcov.info src/clock.ts`. Run `$vc drive "$project" "$T" --use-existing-coverage`. Exit code `0`. stdout has no `> coverage` lines from npm, and the row reads `tick  clock  1 100.0%  1.0`.
- **existing-keep.** In the same transcript, reports after lists `./coverage/lcov.info` with the same two-days-ago time as reports before.
- **existing-two-packages.** `project=$($vc project python-two-pkgs)`. First run `$vc drive "$project" "$T"` (default run: writes `./target/coverage/python/one/lcov.info` and `./target/coverage/python/two/lcov.info`, both with `SF:src/core.py`, and scores `left` `100.0%` `1.0` and `right` `0.0%` `2.0`). Then run `$vc drive "$project" "$T" --use-existing-coverage`. Exit code `0`. stderr has no `coverage run` line, reports after lists both reports with the same timestamps as reports before, and both the table and `.metrics/crap.edn` score `left` `100.0%` `1.0` and `right` `0.0%` `2.0`.
- **existing-split-relative.** `project=$($vc project python-split)`. Write two split reports with `$vc exec "$project" "$T" sh -c 'mkdir -p target/coverage/python/unit target/coverage/python/integration && printf "SF:src/core.py\nDA:1,1\nDA:2,1\nDA:5,0\nDA:6,0\nend_of_record\n" > target/coverage/python/unit/lcov.info && printf "SF:src/core.py\nDA:1,0\nDA:2,0\nDA:5,1\nDA:6,1\nend_of_record\n" > target/coverage/python/integration/lcov.info'`, then run `$vc drive "$project" "$T" --use-existing-coverage`. Exit code `0`. Both `tick` and `tock` score `100.0%` (`CRAP 1.0`) in the table and `.metrics/crap.edn`, and both reports stay on disk.

## Gotchas

- The `typescript-failing` fixture proves no coverage command ran: if one had, stderr would show `npm run coverage` and its exit 1.
