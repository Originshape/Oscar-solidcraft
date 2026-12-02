# Python 3.13 CI Expansion Report — Oscar SolidCraft

**Date:** 2026-12-02
**Branch:** `develop` @ `9eda8cdcc436ca312a8dec9e2cdc627d27159109` (in sync with `origin/develop`)
**Status:** workflow change made **locally, uncommitted** — awaiting owner review and explicit authorization to push
**Predecessor:** `docs/research/python-3.13-compatibility-report.md` (full local audit: 3.13.18, zero failures on Windows)

---

## 1. Workflow changes

`.github/workflows/ci.yml` — **8 lines changed, nothing else** (verified by full-diff review and `git diff --check`):

| Location | Change |
|---|---|
| `windows` job, pwsh loop | `@('3.10', '3.11', '3.12')` → `@('3.10', '3.11', '3.12', '3.13')` |
| `windows` job, step name | "Test Python 3.10, 3.11 and 3.12 sequentially" → "…, 3.12 and 3.13 sequentially" |
| `macos` job, bash loop | `for python_version in 3.10 3.11 3.12` → `… 3.10 3.11 3.12 3.13` (+ step name) |
| `linux` job, bash loop | same (+ step name) |
| `pure-python-tests` job, bash loop | same (+ step name: "Test pure Python on 3.10, 3.11, 3.12 and 3.13 sequentially") |

The CI "matrix" is implemented as sequential per-version loops inside each job (not a GitHub `matrix:` strategy), so the change extends each job's existing loop list — job structure, commands, and the check surface are untouched.

**Unchanged (verified):**
- All five checks keep their names: **Windows, macOS, Linux, Pure Python, Build and inspect distributions**
- The **Package job** untouched (`actions/setup-python@v5` with `python-version: "3.11"`) — not required by the workflow design
- Exactly the **two documented cancellation-test deselections** per test job (8 `--deselect` lines total, byte-identical)
- No new skips/exclusions; no `continue-on-error` (0 occurrences)
- `permissions: contents: read`, `timeout-minutes` (30/30/30/30/15), `concurrency` group + `cancel-in-progress`, pinned action SHAs (`checkout@3d3c42e…`, `setup-uv@1db35dd…`, `setup-python@v5`) — all byte-identical
- Triggers: `push` (main, develop) + `pull_request` — unchanged

## 2. Python versions in each job (after the change)

| Job | Versions | Runner |
|---|---|---|
| Windows | 3.10, 3.11, 3.12, **3.13** | windows-latest |
| macOS | 3.10, 3.11, 3.12, **3.13** | macos-latest |
| Linux | 3.10, 3.11, 3.12, **3.13** | ubuntu-latest |
| Pure Python (`-m "not requires_solidcraft"`) | 3.10, 3.11, 3.12, **3.13** | ubuntu-latest |
| Package (build + inspect) | 3.11 only (unchanged by design) | ubuntu-latest |

## 3. Local validation

1. **YAML syntax:** parses cleanly (`yaml.safe_load` via `uv run --no-project --with pyyaml`); all five jobs, names, timeouts, runners and triggers dumped and confirmed intact.
2. **Loop syntax:** the pwsh `foreach` array and the bash `for` list were both executed locally and iterate 3.10 → 3.13 in order.
3. **Policy invariants:** exactly 8 `--deselect` lines (unchanged), 0 `continue-on-error`, package job pin unchanged.
4. **Diff hygiene:** `git diff --check` clean; the workflow diff is exactly the 8 lines listed in §1.
5. **Relevant tests:** the 3.13 CI leg's exact command sequence (`uv python install 3.13` → `uv sync --python 3.13 --extra dev` → `pytest tests/ -q` + the two deselects) was executed in this session's compatibility audit on this machine (Windows): **362 passed, 7 skipped, 2 deselected, 0 failed** (106 s), plus the real SolidCraft engine and all-tools integration tests. uv resolves CPython 3.13.18 on demand, so the runners do not need a pre-installed 3.13. Dependency resolution on 3.13 is identical to 3.11/3.12.

## 4. CI results

**Not yet available — no push was authorized.** The change exists only in the local working tree of `D:/Oscar-solidcraft` (branch `develop`). GitHub Actions will only exercise the new matrix after the owner commits and pushes `develop` (or opens a PR containing the change). Expected duration impact: each platform job gains one more sequential version iteration (~1–2 min per job based on the audit's 106 s full-suite run on 3.13); timeouts (30 min) leave ample headroom.

After push, verify at: https://github.com/Originshape/Oscar-solidcraft/actions — the `push` run on `develop` must show all five jobs green with the step logs containing `Windows / Python 3.13`, `macOS / Python 3.13`, `Linux / Python 3.13`, and `Pure Python / Python 3.13` groups.

## 5. Remaining limitations

1. **Cross-platform 3.13 evidence pending:** this change is the mechanism to obtain it; until a pushed run is green, Python 3.13 stays Windows-verified only (the compatibility report's CONDITIONALLY SUPPORTED verdict).
2. **README wording:** the local (uncommitted) README keeps the accurate evidence statement — "Current test evidence covers Python 3.10, 3.11, 3.12 and 3.13" — and does **not** claim cross-platform 3.13 support. Once the new matrix passes on all platform jobs, the wording may be upgraded to a plain supported-versions statement (e.g. "Python 3.10–3.13 supported"), if desired. All local README/research edits from the compatibility audit are preserved alongside this change.
3. The package job still builds on 3.11 (unchanged by design; the audit verified the wheel/sdist build works on 3.13 too, so a future extension is safe but unnecessary).
4. Nothing was merged, pushed, tagged, published, or discarded; no repository settings were touched.

## 6. Next step (requires owner authorization)

Commit `.github/workflows/ci.yml` (and optionally the README + research docs) to `develop` and push. On a green run, record the run URL in this report and update the README wording per §5.
