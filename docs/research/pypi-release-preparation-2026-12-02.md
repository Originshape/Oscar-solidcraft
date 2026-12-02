# PyPI Release Infrastructure Preparation — Oscar SolidCraft 0.1.0

**Date:** 2026-12-02
**Source branch:** `develop` @ `47454ff47b096794117e0eac0f3643797b981b2a` (= `origin/develop`)
**Status:** infrastructure prepared and validated **locally** — nothing committed, pushed, published, tagged, or uploaded (all git operations await explicit owner authorization). `main` remains `4754b7ca004a45877c151f530730aa9d2e963de0`, untouched.

This report is the owner's manual for tomorrow's release. The two working-tree deliverables (uncommitted, for review) are:

- `README.md` — modified (release-blocker fixes, §2)
- `.github/workflows/release.yml` — new (Trusted Publishing workflow, §3)

---

## 1. README changes (Phase 2)

Five corrections, nothing else — structure, formatting, headings, order and style preserved (`git diff --check` clean; diff is 7 hunks / ~14 lines):

| # | Change | Why |
|---|---|---|
| 1 | Both clone commands → `git clone -b develop https://github.com/Originshape/Oscar-solidcraft.git` (tool route and editable route), plus one explanatory clause on the "Clone the repository" line | The default branch `main` is stale (predates the browser fix, the 0.53.0 test fix, CI and this README); a plain clone shipped code whose own documented test command failed on Windows (evidence: `readme-installation-testing-report.md`) |
| 2 | Example path `C:\Users\amrut\oscar-solidcraft\…` → `C:\Users\YourName\Oscar-solidcraft\…` | Removes the real username from the shipped sdist/wheel (privacy finding of the post-merge audit) and fixes capitalization |
| 3 | Heading `### Run from a cloned repository&#x20;` → `### Run from a cloned repository` | Removes the literal HTML-entity artifact |
| 4 | "Open your cloned `oscar-solidcraft` repository" → `` `Oscar-solidcraft` `` | Directory-name capitalization (matters on case-sensitive filesystems; the `cd` commands already used the correct case) |
| 5 | PyPI section wording | Verified already correct — "not yet published on PyPI" / "available after publication" / "Once the package is published…" — **no change needed**; nothing claims the package is published |

The explanatory clause on the clone line ("the `-b develop` selects the branch with the latest fixes until a release is cut from `main`") is the only added sentence; drop it if you prefer bare commands.

## 2. Workflow design — `.github/workflows/release.yml` (Phase 3)

Built per the current official documentation (docs.pypi.org/trusted-publishers/using-a-publisher/ and the packaging.python.org GitHub-Actions publishing guide, both inspected before implementation):

- **Trigger: `workflow_dispatch` only**, with required boolean input `confirm_publish`, **default `false`**. No push/PR triggers — nothing publishes implicitly.
- **`build` job** (ubuntu, `permissions: contents: read` — **no `id-token`**): checkout (pinned, `persist-credentials: false`) → Python 3.12 → uv → `uv build --system-certs` → inspection step that asserts package name `oscar-solidcraft`, wheel version **equals the source `__init__.py` version**, `>=3.10`, Apache-2.0, the CLI entry point, doctrine and license files, sdist contents, and the `docs/research`/`.github` exclusions → uploads `dist/*` as artifact `dist` (`if-no-files-found: error`, 7-day retention).
- **`publish` job** (`needs: build`, gated by `if: github.ref == 'refs/heads/main' && inputs.confirm_publish == true`): ubuntu, **`environment: pypi`** (with project URL), **`permissions: id-token: write` — this job only**, downloads artifact `dist` from the same run only (no `run-id` input), then `pypa/gh-action-pypi-publish` with no username/password/API token (`print-hash: true`).
- **Safety properties (statically verified):** a dispatch from `develop` builds but can never publish; `confirm_publish` false (the default) never publishes; the protected `pypi` environment adds reviewer approval on top; workflow-level `permissions: {}` (deny by default).
- **Pinned third-party actions — every SHA resolved from the official repositories via the GitHub API (not invented):**

| Action | Version | Pinned SHA |
|---|---|---|
| actions/checkout | v7.0.1 | `3d3c42e5aac5ba805825da76410c181273ba90b1` |
| actions/setup-python | v7.1.0 | `6d4fd22b20465ccc0f7354476588e8df7c9ca0e0` |
| astral-sh/setup-uv | v10.4.0 | `1db35dd8eee11c5894872e0b383ae6c406cf738d` |
| actions/upload-artifact | v7.0.2 | `cf430e030ddbb5b0abf93d22962f4752f3646cd9` |
| actions/download-artifact | v8.0.2 | `9000827ccba6bdab643e8b6fd33ac0654aef8333` |
| pypa/gh-action-pypi-publish | v1.14.3 | `7245906fb61fa33a13554f9d5fb856fe61758086` |

## 3. Trusted Publisher configuration — OWNER ACTION (Phase 4)

Do this manually on PyPI (nothing was configured automatically):

1. Sign in at **https://pypi.org/manage/account/publishing/** → **Add a pending publisher**:
   - PyPI project name: `oscar-solidcraft`
   - Owner: `Originshape`
   - Repository: `Oscar-solidcraft`
   - Workflow filename: `release.yml`
   - Environment name: `pypi`
2. A **pending publisher does not reserve the name** — `oscar-solidcraft` is claimed only by the first successful publication. Until then the name remains available to others (currently unclaimed; JSON API returns 404).
3. The workflow uses no secrets: no `PYPI_API_TOKEN` is needed or created.

## 4. GitHub environment `pypi` — OWNER ACTION (Phase 5)

Create it in repository **Settings → Environments → New environment → `pypi`**:

1. **Required reviewers:** add the owner (or a release approver) — every publish run then waits for manual approval. The workflow cannot bypass this.
2. **Deployment branches:** restrict to **`main`** only. This is the reason the environment is main-restricted even though `release.yml` is initially authored on `develop`: the workflow file can live on any branch, but the *publishing* job is doubly gated (`refs/heads/main` condition + environment branch restriction), so even a manually-forced dispatch from `develop` cannot reach PyPI.
3. If the plan supports it, prevent self-approval (GitHub Enterprise lets you block review by the run's actor; on other plans, have a second maintainer approve, or accept self-approval with the confirm+main double gate).
4. No environment secrets — Trusted Publishing needs none.

## 5. Validation results (Phase 6 — all local; no GitHub execution)

| Check | Result |
|---|---|
| YAML parse (PyYAML) | ✅ valid |
| Trigger = `workflow_dispatch` only | ✅ |
| `confirm_publish`: boolean, required, **default false** | ✅ |
| Publish condition = `github.ref == 'refs/heads/main' && inputs.confirm_publish == true` | ✅ |
| `id-token: write` **only** in the publish job; build has none; workflow-level `permissions: {}` | ✅ |
| Environment name exactly `pypi` | ✅ |
| Artifact transfer: upload `dist` → download `dist`, same-run only | ✅ |
| No tokens/credentials (the only "password" string is in a comment) | ✅ |
| **actionlint v1.7.12** (official binary): **zero findings** on `release.yml` and on the unchanged `ci.yml` | ✅ (static lint — not an actual Actions run) |
| Artifacts rebuilt after the README fixes | ✅ see §6 |
| Metadata + contents inspection (incl. `amrut` = 0, entity removed, `-b develop` × 2, YourName path) | ✅ |
| Isolated installs of both new artifacts (Python 3.12 venvs): deps, `--help` exit 0, `--version` 0.1.0, ACP `initialize` full response, exit 0, **0 bytes stderr** | ✅ |
| Full test suite on the modified tree (dedicated venv, repo `.venv` untouched) | ✅ **364 passed, 7 skipped, 0 failed** (126 s) |
| Existing CI workflow unchanged | ✅ `git diff .github/workflows/ci.yml` — 0 lines |

## 6. Fresh artifacts (built from the README-fixed working tree)

Nothing existing was overwritten (repo `dist/` and earlier audit dists identified and untouched). New output dir:

| Artifact | Size | SHA-256 |
|---|---|---|
| `oscar_solidcraft-0.1.0-py3-none-any.whl` | 130,994 B | `7c16b05e244cf7e1bbeb38d40c955b06cd62db29c63cb6a63e8463f2b8b6f7fa` |
| `oscar_solidcraft-0.1.0.tar.gz` | 244,321 B | `a8670dd8f7e12d30c6a5c51f3cbd0308af7308580993adb3f4f6781d1f4410f6` |

Location: `D:/tmp/pypi-infra-audit/dist/` — build tools: uv 0.13.10, hatchling 1.33.0, Windows 10.0.26300. **Not uploaded anywhere.** Note: the workflow rebuilds from source on dispatch, so tomorrow's published artifacts are built by GitHub Actions from the promoted commit (hashes will differ from these local ones by build environment).

## 7. Remaining owner actions (in order)

1. **Review the two local deliverables** (`README.md` diff, `release.yml`) and authorize committing them to `develop` (nothing is committed yet, per the no-unauthorized-commit rule).
2. **Register the PyPI pending publisher** (§3).
3. **Create the GitHub `pypi` environment** with reviewer approval and main-only deployment branches (§4).
4. **Authorize and perform the `develop` → `main` promotion** (the launch decision — explicitly out of scope of this task).
5. Follow the release procedure below.

## 8. Exact release procedure for tomorrow (after the actions above)

1. Owner reviews and authorizes the `develop` → `main` promotion.
2. Owner completes the merge (e.g., merge `develop` into `main`; the release workflow file must be present on `main`).
3. CI passes on the promoted `main` commit (the existing `ci.yml` runs on push to main).
4. Owner manually dispatches `release.yml` **from `main`** (Actions → Release → Run workflow → branch `main`).
5. Owner sets **`confirm_publish` to true** in the dispatch dialog.
6. GitHub requires **approval through the protected `pypi` environment** — the owner (or second approver) approves the pending deployment.
7. The publishing job downloads the run's verified artifacts and uploads them to PyPI via Trusted Publishing (attestations included by default).
8. Owner verifies the package on PyPI: project page `https://pypi.org/project/oscar-solidcraft/`, version 0.1.0, both files present — then `uv tool install oscar-solidcraft` in a clean environment and `--help`/`--version`/ACP as the final smoke test.

None of these steps were performed by this task.

---

## 9. Findings classification (Phase 8)

| Item | Status |
|---|---|
| Package technically ready | **PASS** (364/0 tests, artifacts built + installed + ACP-verified, metadata clean) |
| README ready | **PASS** (blockers fixed locally — uncommitted, awaiting owner review) |
| Workflow ready (design + static validation) | **PASS** (actionlint clean, 8/8 structural checks; **NOT executed on GitHub**) |
| Workflow executed successfully on GitHub | **NOT TESTED** (requires commit + merge + dispatch — owner actions) |
| PyPI Trusted Publisher configured | **BLOCKED** — owner must register the pending publisher (§3) |
| GitHub `pypi` environment configured | **BLOCKED** — owner must create it (§4) |
| Publication authorized | **BLOCKED** — awaiting the owner's explicit go |
| `main` untouched | **PASS** — `4754b7c` throughout; no merge/promotion performed |

**Explicit confirmation: no publication, no upload to PyPI or TestPyPI, no tags, no GitHub release, no commits or pushes, no secrets created or exposed, no repository or PyPI settings changed, and `main` was not modified, merged, promoted, or pushed. The task ends here — awaiting the owner's explicit authorization.**
