# Existing PR CI Validation Report

**Date:** 2026-12-02
**Repository:** `Originshape/Oscar-solidcraft`
**Author of audit:** CI/CD validation agent (read-only audit)
**Scope:** Identify every open PR targeting `develop`, ensure the CI workflow (merged via PR #10) covers each, and validate required checks. No merges, no pushes, no publishes.

---

## A. Summary

| Metric | Count |
|---|---|
| Open PRs discovered (all branches) | **1** |
| PRs targeting `develop` | **1** (PR #6) |
| PRs with all five checks passing on current head SHA | **0** |
| PRs with failed checks | **0** |
| PRs with pending or missing checks | **1** (PR #6 — all five checks **missing**) |

**Bottom line:** PR #6 is the only open PR. It has **no CI runs at all** for its current head because its last push predates the CI workflow's arrival on `develop` (merged in PR #10 at 2026-12-02T04:41:21Z). It is additionally **CONFLICTING** with the new `develop`. No CI failure investigation was possible — there are no runs to investigate. Triggering CI requires an operation on the PR branch (push or PR state change), which requires explicit owner authorization, so no triggering action was performed.

---

## B. PR-by-PR results

Check names below are the **actual GitHub check names** as observed on successful runs of the workflow on `develop` (run `46811663497`): `Windows`, `macOS`, `Linux`, `Pure Python`, `Build and inspect distributions`.

| PR | Source branch | Head SHA | Windows | macOS | Linux | Pure Python | Package (Build and inspect distributions) | Overall |
|---|---|---|---|---|---|---|---|---|
| #6 "Report SolidCraft installation version and OS" | `feature/solidcraft-version-and-chat-reporting` | `ab0b35e0b4c41c23dcb55a9df8f620012f9c20e2` | missing | missing | missing | missing | missing | **BLOCKED** |

PR #6 details:

- **Target branch:** `develop` (only PR targeting `develop`; no open PRs target `main` or any other branch)
- **Author:** `amruthssss` (the repository owner)
- **Created:** 2026-12-01T15:46:31Z · **Last push:** 2026-12-01T16:30:06Z · **2 commits** (`593ad9b`, `ab0b35e`)
- **Mergeability:** `CONFLICTING` (`mergeStateStatus: DIRTY`) — conflicts against current `develop`
- **Existing CI check results:** none — `statusCheckRollup: []`; Checks API returns `total_count: 0` for both `ab0b35e` and the older `593ad9b`; no workflow run has ever executed for branch `feature/solidcraft-version-and-chat-reporting`
- **Files changed by PR #6:** `docs/integration/originshape-app-contract.md`, `src/oscar_solidcraft/acp.py`, `src/oscar_solidcraft/auth/transport.py`, `src/oscar_solidcraft/browser.py`, `src/oscar_solidcraft/gateway.py`, `tests/support/fake_originshape.py`, `tests/test_auth_device.py`, `tests/test_heartbeat.py` (no `.github/` changes, so the merge ref will take the workflow from `develop`)

---

## C. Failure investigation

There are **no failed checks to investigate** — no CI run has ever executed for PR #6. Instead, two blocking conditions were investigated with evidence.

### C.1 Why PR #6 has no CI coverage (workflow timing, not a workflow defect)

**Evidence:**

1. The CI workflow `.github/workflows/ci.yml` did **not** exist on the pre-merge `develop` tip `4754b7c` (`git cat-file -e 4754b7c:.github/workflows/ci.yml` → "path does not exist") and does **not** exist on `origin/main`. It arrived on `develop` only through PR #10's merge (merge commit `909ea57039b9a2e8cb38b1ea9b7502b209587c32`, merged 2026-12-02T04:41:21Z).
2. PR #6's last push was 2026-12-01T16:30:06Z — **before** the workflow landed on the base branch.
3. GitHub only fires `pull_request` triggers on events (opened / synchronize / reopened). It does **not** retroactively schedule runs for pre-existing open PRs when a workflow later appears on the base branch. No synchronize or reopened event has occurred for PR #6 since 2026-12-02T04:41:21Z.
4. The workflow itself is healthy: the `push` run on the merge commit (`46811663497`, SHA `909ea57`) completed with **all five jobs successful**, and the `push` run on the current `develop` tip (`46811904313`, SHA `d8222ce`) also completed with **all five jobs successful** (Windows, macOS, Linux, Pure Python, Build and inspect distributions — all `success`).

**Root cause:** event-timing — the PR predates the workflow on its base branch. This is expected GitHub Actions behavior, not a configuration bug.

### C.2 PR #6 conflicts with `develop` (independent duplicate fix)

**Evidence (read-only `git merge-tree --write-tree origin/develop ab0b35e` — working tree untouched):**

- Merge base of PR #6 and `develop`: `4754b7ca004a45877c151f530730aa9d2e963de0` (pre-PR#10 `develop` tip)
- Exactly **one** conflicting file: `tests/test_auth_device.py` (content conflict). `src/oscar_solidcraft/acp.py` and `tests/test_heartbeat.py` auto-merge.
- Both sides **independently patched the same flaky assertion** in `PollTest` at the same location:

PR #6 side (commit `ab0b35e`, "Fix Windows browser launch and cancellation"):

```python
# Keep the first poll inside the server's minimum interval even when a busy Windows test run pauses
# between `start` and `poll`; the test is about the slow_down transition, not scheduler latency.
self.fake.devices[code.user_code].last_poll = self.fake.clock() + 1
```

`develop` side (commit `0a0aad7`, "ci: align Oscar workflows with OriginShape standards", merged via PR #10):

```python
# Force the first request to arrive before the server's interval; don't depend on local HTTP
# startup latency being shorter than the fake 40 ms interval.
self.fake.devices[code.user_code].last_poll = self.fake.clock() + 60
```

**Root cause:** two parallel fixes for the same test flakiness, inserted at the same line with different constants (`+1` vs `+60`) and comments → content conflict.

**Recommended smallest safe fix (NOT applied — requires authorization):** when resolving, prefer `develop`'s `+60` variant — same mechanism with strictly more headroom against real clock drift between `start` and `poll` (the `+1` variant can still flake if more than one fake-clock unit elapses). A plain merge of `origin/develop` into `feature/solidcraft-version-and-chat-reporting` resolving that one hunk to the `+60` line is both the genuine maintenance commit the PR needs **and** the synchronize event that triggers CI.

### C.3 Trigger options assessed for PR #6

| Option | Feasible? | Notes |
|---|---|---|
| Re-run existing runs | No | No runs exist for the branch at all |
| `workflow_dispatch` | No | The workflow's `on:` block contains only `push` + `pull_request` — no dispatch trigger. Even if added later, a dispatch run is not attached to the PR as a `pull_request` check |
| Close + reopen the PR | Possible, needs owner decision | Fires `pull_request` (reopened) and would run CI on the current head `ab0b35e` with **no commit** — but it mutates PR state, sends notifications, and does not address the conflict |
| Push a commit to the PR branch (incl. "Update branch") | Yes, but **requires explicit owner authorization** | Fires `pull_request` (synchronize); checks attach to the new head SHA. A conflict-resolution merge commit is a genuinely needed, meaningful change — not a CI-trigering dummy commit |

Per the task's safety boundaries ("Do not push to a PR branch unless explicitly authorized by the repository owner"; "If triggering CI requires pushing a commit, stop and request approval"), **no triggering operation was performed**.

---

## D. Actions taken (all read-only)

| # | Operation | Result |
|---|---|---|
| 1 | `git remote -v`; `git rev-parse --show-toplevel`; `git branch --show-current` | Confirmed `origin → https://github.com/Originshape/Oscar-solidcraft.git`, root `D:/Oscar-solidcraft`, branch `feature/assistant-upgrade` |
| 2 | `gh repo view --json ...` | Confirmed `Originshape/Oscar-solidcraft`, default branch `main`, viewer permission `WRITE` |
| 3 | `git fetch origin --prune` | `develop` advanced `4754b7c → d8222ce` |
| 4 | `gh pr view 10` | PR #10 **MERGED** into `develop`, merge commit `909ea57`, merged 2026-12-02T04:41:21Z |
| 5 | `git log 4754b7c..origin/develop` | Confirmed PR #10 merge + CI commits (`34ee63c`, `e2c7f77`, `0a0aad7`) + post-merge `d8222ce` |
| 6 | `git ls-tree origin/develop -- .github/` | Workflow present: `.github/workflows/ci.yml` |
| 7 | `git cat-file -e` on `4754b7c` and `origin/main` | Workflow **absent** on both — proves it arrived via PR #10 |
| 8 | `git show origin/develop:.github/workflows/ci.yml` (full read + grep) | Triggers: `push` (main, develop) + `pull_request`; **no `workflow_dispatch`**; **no `continue-on-error`**; 5 jobs; deselections exactly the 2 documented cancellation tests in all 4 test jobs; Python 3.10/3.11/3.12 in every test job |
| 9 | `git status --short --branch` (×2) | Clean tree; `feature/assistant-upgrade` in sync with its remote; one pre-existing untracked file `docs/research/installation-readiness-2026-12-02.md`; re-verified clean after `merge-tree` analysis |
| 10 | `gh pr list --state open --limit 100` | Exactly **1** open PR: #6 → `develop` |
| 11 | `gh pr view 6` (×2) | Details above; mergeability `UNKNOWN` → `CONFLICTING/DIRTY` after GitHub recomputed |
| 12 | `gh pr diff 6 --name-only` | 8 files; no workflow-file changes |
| 13 | `gh api .../commits/<sha>/check-runs` for `ab0b35e` and `593ad9b` | `total_count: 0` for both |
| 14 | `gh run list --limit 30 --json` | 6 total runs repo-wide: 2 `push` on `develop` (both success), 4 `pull_request` on PR #10's release branch (1 success, 2 failure on superseded SHAs, 1 success final). **None for PR #6's branch** |
| 15 | `gh run view 46811663497` / `gh run view 46811904313` | Both develop runs: all five jobs `success`; actual check names confirmed: `Windows`, `macOS`, `Linux`, `Pure Python`, `Build and inspect distributions` |
| 16 | `git merge-base origin/develop ab0b35e` | `4754b7c` |
| 17 | `git merge-tree --write-tree --name-only origin/develop ab0b35e` | Read-only conflict analysis: 1 conflict in `tests/test_auth_device.py`; `acp.py`, `test_heartbeat.py` auto-merge. Working tree untouched |
| 18 | `git diff 4754b7c ab0b35e -- tests/test_auth_device.py` and `git diff 4754b7c origin/develop -- tests/test_auth_device.py` | Both sides' conflicting hunks documented in §C.2 |
| 19 | Wrote this report | `docs/research/existing-pr-ci-validation-report.md` (untracked, not committed) |

**Not performed (per safety boundaries):** no merge, no push, no force-push, no rebase/amend/reset, no workflow dispatch, no PR close/reopen, no branch-protection or settings changes, no release/PyPI actions, no commits.

---

## E. Remaining work

1. **PR #6 — authorization required to trigger CI.** The genuinely needed change is the conflict resolution (one hunk in `tests/test_auth_device.py`; recommend `develop`'s `+60` variant, per §C.2). Owner must authorize one of:
   - **(a) Recommended:** merge `origin/develop` into `feature/solidcraft-version-and-chat-reporting`, resolve the single hunk, and push — this is both the meaningful maintenance commit and the synchronize event that triggers all five checks on the new head SHA. No force-push, no rebase, no contributor work overwritten (the PR is the owner's own branch).
   - **(b)** Close + reopen PR #6 — runs CI on the current head `ab0b35e` with no commit, but leaves the conflict unresolved (still cannot merge).
   - **(c)** Do nothing — PR #6 stays without checks until its next natural push.
2. **After any triggering action:** re-verify all five checks (`Windows`, `macOS`, `Linux`, `Pure Python`, `Build and inspect distributions`) against the **new** head SHA via the Checks API — a run on an older SHA never validates the head.
3. **Optional hardening (separate change, owner's call):** add `workflow_dispatch` to the workflow if out-of-band manual runs are wanted — noting a dispatch run still would not attach as a PR check.
4. **Monitoring note:** `develop`'s own runs are green; nothing on `develop` itself is failing or pending.

---

## F. Merge readiness

| PR | Classification | Justification |
|---|---|---|
| #6 | **BLOCKED** | Missing CI run for current head SHA `ab0b35e` (no run exists, not merely pending) **and** `CONFLICTING`/`DIRTY` merge state against `develop`. Triggering CI requires an operation on the PR branch that needs explicit owner authorization. |

No PR is READY FOR REVIEW/MERGE, NOT READY (failed checks), or PENDING (queued/running) — the sole open PR has no checks at all.

---

## Follow-up: PR #6 conflict resolution and CI trigger (authorized 2026-12-02, same day)

The repository owner explicitly authorized integrating `origin/develop` into PR #6's branch, resolving the single conflict, and pushing with a normal fast-forward push (no force, no rebase, no merge of the PR). Executed in the branch's existing worktree `D:/tmp/oscar-solidcraft-feature` (clean, local = remote = `ab0b35e` before starting):

1. **Merge:** `git merge origin/develop` (`d8222ce`) into `ab0b35e` — one conflict, as predicted: `tests/test_auth_device.py`. `acp.py`/`test_heartbeat.py` auto-merged.
2. **Resolution:** kept `develop`'s variant per authorization: `self.fake.devices[code.user_code].last_poll = self.fake.clock() + 60`. Resolved file is byte-identical to develop's (PR #6's only change to that file was the superseded duplicate flake fix). No conflict markers remain anywhere; `git diff --check` findings are pre-existing in develop's own committed files (e.g. trailing blank line in `out/acceptance-2026-12-01/acceptance-report.md`), untouched.
3. **Nothing discarded (verified):** diffs of `transport.py` + `browser.py` vs merge base are byte-identical (same md5) on both sides — develop already carried those exact changes. PR #6's net contribution on top of develop remains 5 files, +53/−1.
4. **Tests (worktree's own `uv sync --python 3.11 --extra dev` venv, editable install):**
   - `tests/test_auth_device.py`: **19 passed** (5.3 s)
   - Full suite with CI's exact deselects: **362 passed, 7 skipped (real-engine tests self-skip without `SOLIDCRAFT_CLI`), 2 deselected (the documented timing-flaky cancel tests), 0 failures** (145.7 s)
5. **Commit:** `679a7713296ef494a45ed7aa89864be034d2ae9c` — merge commit, parents `ab0b35e0` (PR branch) + `d8222ce8` (develop tip). Resolution hunk vs the PR parent = exactly the 3-line `+1 → +60` swap.
6. **Push:** normal fast-forward `ab0b35e..679a771`, no force flags — `git push origin feature/solidcraft-version-and-chat-reporting`. Remote head verified = local = `679a771`.
7. **CI:** run [`46814455756`](https://github.com/Originshape/Oscar-solidcraft/actions/runs/46814455756) — `pull_request` event on the exact head `679a7713`, **conclusion: success**. Checks API on `679a7713` (authoritative):

   | Check | Conclusion |
   |---|---|
   | Windows | **success** |
   | macOS | **success** (2m41s) |
   | Linux | **success** |
   | Pure Python | **success** |
   | Build and inspect distributions | **success** |

8. **PR #6 after push:** OPEN, **not merged** (`mergedAt: null`), head `679a7713`, base `develop`, `mergeable: MERGEABLE`, `mergeStateStatus: CLEAN`, PR check rollup = the five checks above, all `SUCCESS`.
9. **Updated classification:** PR #6 moves **BLOCKED → READY FOR REVIEW/MERGE** — all five checks pass on the current head SHA. The merge decision itself remains the owner's; nothing was merged by this work.

Non-blocking CI annotations (informational, from GitHub): Node.js 20 deprecation warning for `actions/setup-python@v5` (package job) and a macOS arm64 runner capacity note. No action required for this PR.
