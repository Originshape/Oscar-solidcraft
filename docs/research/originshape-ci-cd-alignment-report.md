# Oscar CI/CD alignment with OriginShape conventions

**Audit date:** 2026-12-02

**Branch:** `release/0.1.0-readiness-integration`

**Base before this change:** `e2c7f772db5376e99fb2af0c2736e1dfb0654e88`

**Verdict:** **PARTIAL — local CI alignment is implemented and validated; remote CI and repository policy verification remain unavailable without pushing or owner access.**

## Repositories inspected

The audit used actual workflow, build, dependency, and release files on these default branches:

| Repository | Ref inspected | Findings |
|---|---|---|
| [Originshape/originshape-app](https://github.com/Originshape/originshape-app/tree/aa9a6984364784cf1d26efdef01b0a28b45e0448) | `master`, `aa9a6984364784cf1d26efdef01b0a28b45e0448` | Private repository; workflow, Dependabot, CODEOWNERS, Makefile, and release checklist were accessible. |
| [Originshape/OriginShape-Studio](https://github.com/Originshape/OriginShape-Studio/tree/259d4f59aa41955017651a55de30caff5d858266) | `master`, `259d4f59aa41955017651a55de30caff5d858266` | Private repository; CI, desktop build, release workflow, and `pyproject.toml` were accessible. |
| [Originshape/Oscar-Freecad](https://github.com/Originshape/Oscar-Freecad/tree/823b8e7158a3462a251e7d548248487a3e5414b7) | `main`, `823b8e7158a3462a251e7d548248487a3e5414b7` | Public repository; CI and tag-release workflow were accessible. |
| [Originshape/Oscar-Freecad-archive](https://github.com/Originshape/Oscar-Freecad-archive/tree/823b8e7158a3462a251e7d548248487a3e5414b7) | `main`, same commit as Oscar-Freecad | Private archive; its inspected CI and release workflows matched Oscar-Freecad. |
| [Originshape/Oscar-solidcraft](https://github.com/Originshape/Oscar-solidcraft/tree/4754b7ca004a45877c151f530730aa9d2e963de0) | `develop`, `4754b7ca004a45877c151f530730aa9d2e963de0` | Private repository. The CI workflow being aligned is on this branch/PR; `.github/workflows/ci.yml` was not yet present on `develop` at the inspected ref. |

No pull request template or issue template was present in the inspected `.github` trees. Originshape's private repos were accessible for file inspection; GitHub rulesets were not: the API returned HTTP 403, stating the feature requires GitHub Pro or a public repository.

## Organization conventions found

The inspected repositories do **not** share one identical CI/CD design. The common pattern is CI on pull requests, validation on the repository's primary branch, and project-specific test jobs. Runtime setup and release mechanics differ by product.

### Monorepo application

At [originshape-app `.github/workflows/ci.yml`](https://github.com/Originshape/originshape-app/blob/aa9a6984364784cf1d26efdef01b0a28b45e0448/.github/workflows/ci.yml#L9-L22), CI runs on pushes to `master` and all pull requests. It grants `contents: read`, cancels superseded pull-request runs while keeping push runs independent, and pins actions to full commit SHAs. API and web jobs use locked `uv`/npm installs, caches, dependency vulnerability checks, tests, lint/format/type checks, builds, and migrations. A separate every-run secret-history job verifies a pinned Gitleaks binary checksum. The end-to-end job uploads failure artifacts and tears down its stack.

[`.github/dependabot.yml`](https://github.com/OriginShape/originshape-app/blob/aa9a6984364784cf1d26efdef01b0a28b45e0448/.github/dependabot.yml) groups weekly dependency updates and targets `develop`; [`.github/CODEOWNERS`](https://github.com/OriginShape/originshape-app/blob/aa9a6984364784cf1d26efdef01b0a28b45e0448/.github/CODEOWNERS) assigns a reviewer. These are observed in this repository, not proven organization-wide standards.

The [release checklist](https://github.com/Originshape/originshape-app/blob/aa9a6984364784cf1d26efdef01b0a28b45e0448/docs/RELEASE_CHECKLIST_R1.md#L38-L43) describes branch protection requiring API, Web, and End-to-end checks, CODEOWNERS, secret scanning, and Dependabot on `develop` and `master`. This is a checklist item describing intended setup; it is not proof the settings are active.

### Studio and FreeCAD Oscar

[OriginShape-Studio CI](https://github.com/Originshape/OriginShape-Studio/blob/259d4f59aa41955017651a55de30caff5d858266/.github/workflows/ci.yml#L4-L17) uses Python 3.11 with pip, timeouts, pip caching, a test/lint job, a solver oracle job, and a benchmark smoke job with cached fixtures and uploaded results. Its workflow uses version-tagged actions rather than SHA pins. The desktop workflow separately builds and smoke-tests macOS, Windows, and Linux installers and uploads artifacts.

[Studio release](https://github.com/Originshape/OriginShape-Studio/blob/259d4f59aa41955017651a55de30caff5d858266/.github/workflows/release.yml#L7-L18) runs on `master` pushes, `v*` tags, or manual dispatch. Its version job gates publication and the workflow is not cancelled by another run.

[Oscar-Freecad CI](https://github.com/Originshape/Oscar-Freecad/blob/823b8e7158a3462a251e7d548248487a3e5414b7/.github/workflows/ci.yml#L4-L9) has a pure test job followed by real FreeCAD tests on Linux, macOS, and Windows. It downloads upstream installers and checks SHA-256 files before testing. Its [tag workflow](https://github.com/Originshape/Oscar-Freecad/blob/823b8e7158a3462a251e7d548248487a3e5414b7/.github/workflows/release.yml#L1-L22) checks the version and attaches a ZIP plus checksum to a GitHub release.

### Comparison with Oscar

| Area | Evidence from inspected repositories | Oscar before this change | Local alignment / remaining difference |
|---|---|---|---|
| Workflow name and triggers | CI workflows use pull requests; push filters match each product's primary branch. | `CI`; push to `main`/`develop`; PRs limited to those base branches. | Kept `CI` and push filters; PR trigger now runs for all target branches, matching the inspected repositories' broad `pull_request` triggers. |
| Jobs and coverage | No common matrix shape: app separates API/Web/E2E/security; Studio separates tests/oracle/benchmark; FreeCAD separates pure and OS app tests. | Four sequential test jobs plus package inspection. | Preserved the four visible test checks and separate package job; did not copy unrelated frontend or CAD installer jobs. |
| Python and dependency setup | App uses locked `uv`; Studio uses pip; FreeCAD tests the Python bundled with its target application. | Python 3.10–3.12 via `uv`; no committed `uv.lock`. | Kept `uv` and the three-version coverage. Did not add a lock because dependency-locking practice differs across repos and a lock requires separate maintenance decisions. |
| Action security | Current app CI pins actions by SHA; Studio and FreeCAD still use action version tags. | `setup-uv` was SHA-pinned; checkout used `@v4`. | Checkout now uses the app's observed SHA-pinned `actions/checkout` v7.0.1 and sets `persist-credentials: false`; `setup-uv`'s existing SHA pin remains. |
| Permissions and run control | App uses least-privilege permissions and cancels obsolete PR runs; Studio also uses concurrency cancellation. | No explicit workflow permission or concurrency policy. | Added `contents: read` and app-style PR concurrency. New PR commits supersede prior PR runs; push runs remain independent. |
| Time limits and cache | App and Studio set job timeouts and use dependency/fixture caches; FreeCAD lacks a common cache scheme. | No job timeouts; no common cache configuration. | Added 30-minute test-job and 15-minute package-job timeouts. Did not add cache configuration because `uv` setup and job reuse differ across references and this workflow installs three interpreters sequentially. |
| Security checks | App scans dependencies and Git history; these checks are not present in the inspected Studio or FreeCAD workflows. | No dependency audit, secret-history scan, Dependabot, or CODEOWNERS in the current checkout. | Not copied as an assumed organization rule. Recommend evaluating dependency and secret scanning with the owner, including any required GitHub plan/settings. |
| Packaging | Studio attaches signed/platform artifacts to a GitHub release; FreeCAD attaches a version-checked ZIP. | Separate wheel/sdist build and archive validation; package is not yet published. | Preserved the existing package validation. No release or publishing workflow was added. |
| PR policy | App checklist documents intended required checks and CODEOWNERS; actual settings were not available through the API. | Oscar settings likewise not verifiable. | No repository settings changed. See policy limits below. |

## Changes implemented locally

1. `.github/workflows/ci.yml`
   - Kept the four test jobs: `windows`, `macos`, `linux`, and `pure-python-tests`, plus the separate `package` job.
   - Kept Python 3.10, 3.11, and 3.12 sequential in each job, all nine OS/Python full-suite combinations, the pure-test marker, and exactly the two cancellation deselections.
   - Added workflow-level `contents: read` permissions.
   - Changed the pull-request trigger to run for any target branch; push triggers remain `main` and `develop`.
   - Added the app's PR-only supersession behavior. A new commit to the same PR cancels its older run; branch-push jobs use unique run IDs and are not cancelled by later pushes.
   - Pinned checkout to the SHA used by the inspected app CI and disabled persisted checkout credentials. Kept the existing SHA-pinned `setup-uv` action and its version.
   - Added 30-minute test-job and 15-minute package-job timeouts.
   - Left the package build and distribution inspection steps unchanged.
2. `tests/test_auth_device.py`
   - Removed a timing race in the existing poll regression. It previously depended on the local HTTP server handling the first request within a roughly 40 ms fake interval; under faster startup it skipped the expected `slow_down` response. The fixture now sets the fake server's prior poll timestamp into the future before that request. The test still exercises the real client/server slow-down path and remains selected by CI.
3. `docs/research/originshape-ci-cd-alignment-report.md`
   - This evidence and comparison report.

No production code or repository settings were changed. No additional test exclusions, broad skips, or `continue-on-error` were added.

## PR checks, branch protection, and release recommendations

GitHub's classic branch-protection endpoint returned HTTP 404 for Oscar's `main` and `develop`. The rulesets endpoint returned HTTP 403 with a message that the feature requires GitHub Pro or a public repository. Therefore I could not verify active required checks, reviews, approval count, merge strategy, or ruleset enforcement for Oscar. The app checklist describes a desired policy, but its active settings could not be verified either. The API also did not establish how `develop` checks are configured beyond the checked-in workflow. **No GitHub settings were changed.**

Oscar's README says the package is not yet published, and no Oscar release workflow exists in the inspected repository tree. The relevant organization examples are Studio's tag/manual GitHub release and FreeCAD Oscar's `v*` ZIP release; neither is a PyPI workflow. Recommended Oscar path:

1. Keep PR and branch CI as validation only.
2. On an explicit version tag, validate the package version and build/inspect the wheel and sdist without publishing.
3. Publish only through PyPI Trusted Publishing (OIDC), from a manually approved production GitHub environment with a required reviewer and narrowly scoped permissions. Never publish on a PR or ordinary branch merge.
4. Configure the PyPI trusted publisher and environment approval in GitHub/PyPI settings before enabling a publish job.

This task did not create or trigger a release/publishing workflow. Setting up GitHub environments, branch protection, required reviewers/checks, or PyPI trusted publishing requires owner approval and account access.

## Validation

- YAML parsed successfully with PyYAML; structural assertions verified exactly four test jobs, sequential Python 3.10/3.11/3.12 coverage, all nine OS/Python combinations, pure selection, and only the two documented cancellation deselections.
- Structural comparison verified the package job's build and archive-inspection steps are unchanged.
- `tests/test_auth_device.py::PollTest::test_polling_too_fast_gets_slow_down_and_the_interval_grows_by_five` passed five isolated repetitions on each of Python 3.10, 3.11, and 3.12 after the deterministic fixture correction: **15/15 passed**.
- Focused local regression selection (doctrine, oversized-response transport, poll slow-down, and browser command parsing) passed **12/12 on Python 3.10, 3.11, and 3.12**.
- Earlier integration evidence recorded full Windows test-suite passes on Python 3.10, 3.11, and 3.12 (357 passed, 7 skipped, 2 deselected per version) and a pure suite pass (357 passed, 2 skipped, 7 deselected). Those full suites were not rerun for this CI and deterministic test-fixture change.
- No GitHub Actions run was triggered for this local change. Remote workflow results remain pending; this branch must not be pushed without separate approval.
- `git diff --check` and the final diff review passed before the local commit.

## Remaining gaps

- Actual GitHub branch rules, required checks, review policies, and merge strategy could not be verified through available private-repository APIs.
- Remote CI results are not available because these changes remain local.
- No PyPI trusted publisher or required-approval environment was configured; no release was performed.
- No Dependabot, CODEOWNERS, dependency audit, or Gitleaks scan was added because the inspected evidence shows these only in the app monorepo rather than as a consistent cross-repository convention.
