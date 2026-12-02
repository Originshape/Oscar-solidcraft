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

Delivered via **PR [#11](https://github.com/Originshape/Oscar-solidcraft/pull/11)** ("Add Python 3.13 to cross-platform CI", branch `ci/python-3.13-cross-platform` → `develop`, **open, not merged**). Two green runs, both verified at the job-log level (the `Python 3.13` group header, the `Using CPython 3.13.18` line and the pytest summary inside that group — not just a green check):

- Run [`46821534044`](https://github.com/Originshape/Oscar-solidcraft/actions/runs/46821534044) (`pull_request`, head `426a9b1` — the CI expansion + docs commit): all five checks `success`.
- Run [`46822593673`](https://github.com/Originshape/Oscar-solidcraft/actions/runs/46822593673) (`pull_request`, head `258a72f` — after the README supported-versions wording): all five checks `success`.

Python 3.13.18 per platform job (from the actual step logs):

| Job | `Python 3.13` group result |
|---|---|
| Windows | 362 passed, 7 skipped, 2 deselected |
| macOS | 363 passed, 6 skipped, 2 deselected |
| Linux | 363 passed, 6 skipped, 2 deselected |
| Pure Python | 363 passed, 1 skipped, 7 deselected (the 6 `requires_solidcraft` skips + 1 platform skip) |
| Build and inspect distributions | 3.11 by design — wheel + sdist built and all inspection assertions passed |

The skip-count differences between platforms are identical across all four Python versions in the logs (pre-existing platform variance, not 3.13-specific). Duration impact per job: one extra iteration (~45–80 s), well inside the 30-minute timeouts.

## 5. Remaining limitations

1. ~~Cross-platform 3.13 evidence pending~~ **Resolved:** all four platform jobs pass on Python 3.13.18 (§4). The compatibility report's CONDITIONALLY SUPPORTED verdict can be lifted to SUPPORTED once this PR merges.
2. ~~README wording~~ **Updated in this PR** (commit `258a72f`, after CI passed): "Supported Python versions: 3.10, 3.11, 3.12 and 3.13."
3. The package job still builds on 3.11 (unchanged by design; the audit verified the wheel/sdist build works on 3.13 too, so a future extension is safe but unnecessary).
4. The PR is not merged; nothing was tagged, published, or discarded, and no repository settings were touched. The merge decision stays with the owner.

## 6. Next step

~~Commit and push.~~ Done: branch `ci/python-3.13-cross-platform` pushed and [PR #11](https://github.com/Originshape/Oscar-solidcraft/pull/11) opened against `develop`; all five checks green on the current head with 3.13 verified in the logs (§4). The only remaining step is the owner's merge decision — GitHub Actions has validated the change; per the task rules it was not merged.
