# Oscar local release integration report

**Status: PASS for local implementation and verification; remote platform results pending.** The cross-platform workflow and independent pure-Python selection are in place and locally checked. Windows test evidence and package inspections pass. GitHub-hosted macOS and Linux results are pending because this branch remains local.

## Scope and Git state

- Starting base: `515b066a9457bad89e961586e73014aa196cbd6d` (`feature/assistant-upgrade`).
- Codex source branch: `fix/installation-doctrine-crlf` at `7ab2e9773c04792ee4bfa3027c567e4fb1cdbdbe`.
- ZCode source branch: `docs/ci-pypi-install-readiness` at `f32877352903a29a2b4fe533747718c3dddf83e5`.
- Integration branch: `release/0.1.0-readiness-integration`, isolated local worktree.
- Integration commits: `ffdaaab` (Codex branch merge), `9faabf3` (ZCode branch merge), and `508e1ce` (integration corrections). The final pre-commit audit covers the five exact paths listed below; its one local commit hash is returned in the audit completion message because a content-derived commit cannot include its own hash in its contents.
- The original worktrees and shared checkout were left in place. No remote branch was pushed or changed, and nothing was merged to `main` or `develop` or published to PyPI.

## Compatibility metadata

`pyproject.toml` retains `requires-python = ">=3.10"`. It was not given a Python 3.13 upper bound. The README retains Python 3.10 as its minimum and now says the test evidence covers Python 3.10, 3.11, and 3.12; Python 3.13 has not been tested. No Python 3.13 compatibility claim is made.

## CI exclusion review

- Removed the poll-test exclusion after the deterministic fake-clock setup was inspected and the poll test passed three consecutive runs. In the final integrated tree it also passed in the focused run below.
- Removed the browser-test exclusion after inspection confirmed the test uses a fake command recorder and does not launch a real browser. On Windows the test exposed command parsing of quoted `BROWSER` values; the targeted parser correction is in `src/oscar_solidcraft/browser.py`. The browser test passed in the final focused run.
- Kept only `tests/test_acp_e2e.py::CancelTest::test_cancel_while_the_model_is_streaming` and `tests/test_gateway.py::RoundTest::test_cancelling_stops_the_stream_at_once` deselected by `.github/workflows/ci.yml`. Local Windows runs reproduced the former's 10-second response wait timeout and the latter's approximately 30-second blocked close against a sub-second assertion. They were not broadly skipped and remain runnable outside the CI command.
- Updated the Windows CI comment to say the job verifies the CRLF doctrine fix after checkout.
- The workflow was parsed and its two deselections were checked before final packaging; the local full-suite runs used those exact two exclusions.

## Cross-platform CI implementation

At commit `34ee63c`, the workflow represented the nine full-suite OS/Python combinations as a matrix, producing nine separate test checks, and represented the pure suite as three checks. The revised workflow consolidates them into four test jobs while retaining the same combinations and pure-test versions.

The updated `.github/workflows/ci.yml` defines four sequential test checks:

- `windows` (`Windows`): `windows-latest`; sequentially installs and tests Python 3.10, 3.11, and 3.12.
- `macos` (`macOS`): `macos-latest`; sequentially installs and tests Python 3.10, 3.11, and 3.12.
- `linux` (`Linux`): `ubuntu-latest`; sequentially installs and tests Python 3.10, 3.11, and 3.12.
- `pure-python-tests` (`Pure Python`): `ubuntu-latest`; sequentially installs and tests Python 3.10, 3.11, and 3.12 with `pytest -m "not requires_solidcraft"`. The marker is registered in `pyproject.toml` and applied only to `test_acceptance_headless.py`, `test_clarify_headless.py`, `test_parameters_headless.py`, `test_solidcraft_all_tools.py`, and `test_solidcraft_real.py`.

All four test jobs use the existing pinned `setup-uv` action. Each version loop prints its Python version and runs `uv python install`, `uv sync --python <version> --extra dev`, then pytest. Bash jobs use `set -euo pipefail`; the Windows PowerShell loop checks every native-command exit code. A failing version fails its job. The same two cancellation tests are the only explicit deselections.

The separate `package` job (`Build and inspect distributions`) is unchanged: Ubuntu/Python 3.11 runs `uv build --system-certs` and standard-library archive inspection for metadata, CLI entry point, modules, doctrine, license files, and research-report exclusion.

Test classification: the remaining tests use local fake HTTP/MCP servers, mock OS backends, temporary files, and/or child Python processes. They do not require a public OriginShape service, account, credentials, GUI, or CAD software. `test_auth_keystore.py` exercises Windows Credential Manager, macOS Keychain, and Linux SecretTool through fakes; the real macOS keychain test is explicitly opt-in and is not enabled in CI. Native Windows browser, stdio, and credential paths are exercised on the Windows matrix; macOS/Linux platform paths are exercised on their respective runners. The clarification CAD test also needs an existing audit model fixture; it remains excluded from pure tests and is skipped in ordinary CI unless both its fixture and SolidCraft CLI are supplied.

The local pure-Python command was:

```powershell
python -m pytest tests/ -m "not requires_solidcraft" -q --deselect tests/test_acp_e2e.py::CancelTest::test_cancel_while_the_model_is_streaming --deselect tests/test_gateway.py::RoundTest::test_cancelling_stops_the_stream_at_once
```

On Windows/Python 3.11.15 it returned **357 passed, 2 skipped, 7 deselected in 87.38 seconds**. The 7 deselections comprise the five `requires_solidcraft` tests and the two documented cancellation tests. The workflow YAML parsed successfully; assertions verified exactly four test jobs, three sequential Python versions per job, all nine OS/Python combinations, only the two cancellation exclusions, and that the package job is unchanged. The local package archive inspection also passed on Windows/Python 3.11.15; it is not a GitHub-hosted package-job result.

No GitHub Actions run was triggered: the branch is intentionally not pushed. Windows results are available from the previous local full-suite runs below. **macOS and Linux results are pending actual GitHub Actions execution**; they are not represented as passed.

## Test evidence

Full Windows CI-equivalent command:

```powershell
python -m pytest tests/ -q --deselect tests/test_acp_e2e.py::CancelTest::test_cancel_while_the_model_is_streaming --deselect tests/test_gateway.py::RoundTest::test_cancelling_stops_the_stream_at_once
```

| Python | Result |
| --- | --- |
| 3.10.22 | 357 passed, 7 skipped, 2 deselected (107.06 s) |
| 3.11.15 | 357 passed, 7 skipped, 2 deselected (105.35 s) |
| 3.12.1 | 357 passed, 7 skipped, 2 deselected (105.25 s) |

The previous failure and its root cause are detailed in [oversized-auth-response-fix-report.md](oversized-auth-response-fix-report.md). The fake server declared `Content-Length: 1000010`; Windows `requests`/urllib3 raised a read timeout while trying to consume the body, and the general request-exception handler mapped that incomplete read to `unavailable`. The transport now rejects a declared length above the existing 1,000,000-byte limit before reading the body. Missing, invalid, or in-limit declarations still use the existing streamed byte cap, and genuine dropped connections remain `unavailable`.

After the four-job workflow consolidation, a focused local regression selection ran sequentially under the existing Python 3.10, 3.11, and 3.12 environments. It covered doctrine, oversized-response handling, the device-flow poll test, and browser command parsing: **12 passed on each version**. An initial attempt to run all three interpreter selections concurrently had the poll test fail under Python 3.10 and 3.12; the same selections passed when rerun sequentially on all three versions. No poll exclusion was added. The exact workflow structure was parsed and checked: four test jobs, three versions in each, nine full-suite OS/Python combinations, pure-test marker, two explicit cancellation deselections, and a package job structurally unchanged from the prior commit.

Authentication suite: **231 passed, 2 skipped** across auth basics, device flow, loopback, sessions, redaction, keystore, and fake-server tests. The focused oversized-response test and the no-body-read regression both pass.

Focused command after the parser correction:

```powershell
python -m pytest tests/test_auth_device.py::PollTest::test_polling_too_fast_gets_slow_down_and_the_interval_grows_by_five tests/test_auth_loopback.py::BrowserOpenerTest::test_only_web_urls_are_opened_and_always_as_one_argument -q
```

Result: **2 passed in 2.30 seconds**.

## CRLF checkout verification

A fresh local clone was made with `core.autocrlf=true`. Git attributes kept the Python and Markdown source as LF; the packaged doctrine had zero CRLF pairs. The doctrine measured 11,960 normalized characters against the unchanged 12,000-character cap, and the final `## How to answer` section was present. `tests/test_doctrine.py` passed: **8 passed**.

## Build and package inspection

Build command:

```powershell
Remove-Item Env:SSL_CERT_FILE -ErrorAction SilentlyContinue
uv build --system-certs
```

This used the trusted Windows system certificate store with verification enabled. It did not change machine settings or use a trust bypass.

Artifacts rebuilt from the integration tree:

| Artifact | Size | SHA-256 |
| --- | ---: | --- |
| `oscar_solidcraft-0.1.0-py3-none-any.whl` | 130,432 bytes | `1076fef0f56f4cc6fbd016bd4fde609662b05d1344f2835f7814e9124461e887` |
| `oscar_solidcraft-0.1.0.tar.gz` | 241,025 bytes | `1c8c4387ce228886b8384fd2dda3d16a275022f30f862782b5dceebd93e4b3eb` |

Both archives contain the doctrine Markdown and Python modules. The wheel contains the `oscar-solidcraft` console entry point, `oscar_solidcraft.cli:main`; package metadata reports version `0.1.0`, Python `>=3.10`, and Apache-2.0. `LICENSE` and `NOTICE` are present. The sdist excludes `docs/research`, virtual environments, build output, `.git`, and `node_modules`. A scan found no personal README path or credential-pattern matches in the archives. Twine was unavailable, so `twine check` was not run; archive metadata was inspected directly.

## Clean installation smoke tests

The wheel and sdist were independently installed into new Python 3.11.15 environments outside the worktree. For both:

- `oscar-solidcraft --version` printed `oscar-solidcraft 0.1.0` and exited 0.
- `oscar-solidcraft status` printed signed-out status and exited 1 as designed; stderr was empty.
- Installed doctrine loaded at 11,960 characters, below the 12,000-character cap, with the final section present.
- ACP `initialize` exited 0, returned one JSON-RPC line with response id 1 and agent name `oscar-solidcraft`, and wrote nothing to stderr.

## Changed files in the integration result

- `.gitattributes` — LF rules for Python and Markdown.
- `.github/workflows/ci.yml` — Windows/macOS/Linux and Python 3.10–3.12 matrix, independent pure-test and package jobs, and only the two evidenced streaming-cancellation deselections.
- `README.md` — installation and Python evidence updates; replaced the personal Windows path in the executable example with `YourName`.
- `pyproject.toml` — retains `>=3.10`, excludes internal `docs/research/**` from sdist, and registers the pure-test marker.
- `src/oscar_solidcraft/browser.py` — Windows parsing correction required by the fake-browser regression test.
- `src/oscar_solidcraft/auth/transport.py` — reject an oversized declared `Content-Length` before reading the response.
- `src/oscar_solidcraft/doctrine.py` — normalize CRLF before applying the doctrine length limit.
- `tests/test_auth_basics.py` — assert the oversized response status, and verify early rejection does not read the body.
- `tests/test_acceptance_headless.py`, `tests/test_clarify_headless.py`, `tests/test_parameters_headless.py`, `tests/test_solidcraft_all_tools.py`, `tests/test_solidcraft_real.py` — explicit `requires_solidcraft` markers for pure-test selection.
- `tests/test_doctrine.py` — doctrine loading and stability regression coverage.
- `docs/research/crlf-installation-fix-report.md` — source branch report.
- `docs/research/oversized-auth-response-fix-report.md` — root cause and verification for the transport fix.
- `docs/research/public-release-readiness-report.md` — installation and CI notes from the ZCode branch.
- `docs/research/final-release-integration-report.md` — this integration report.

## Final pre-commit audit

The pre-commit audit against `508e1ce` found five intended paths and produced local commit `8b33aa82e96975add2d2fbc0854b0eb168bfc25d`. The earlier cross-platform CI expansion was committed locally with the following eight paths:

- `.github/workflows/ci.yml`
- `pyproject.toml`
- `tests/test_acceptance_headless.py`
- `tests/test_clarify_headless.py`
- `tests/test_parameters_headless.py`
- `tests/test_solidcraft_all_tools.py`
- `tests/test_solidcraft_real.py`
- `docs/research/final-release-integration-report.md`

The subsequent check-consolidation change updates only `.github/workflows/ci.yml` and this report. It replaces the test matrices with four sequential test jobs; it does not change production code or package validation.

The original five audit paths were:

- `README.md`
- `src/oscar_solidcraft/auth/transport.py`
- `tests/test_auth_basics.py`
- `docs/research/final-release-integration-report.md` (also updated by the current CI commit)
- `docs/research/oversized-auth-response-fix-report.md`

The README keeps Python 3.10 as the minimum and limits verified-version claims to 3.10–3.12. `pyproject.toml` remains `>=3.10`; `.gitattributes`, CI exclusions, doctrine normalization and the 12,000-character limit were checked. The sdist contains no `docs/research` files. The reviewed diff had no credential-pattern hits or user-specific machine paths; the README executable path is an explicit `YourName` placeholder. `git diff --check` passed.

The original Codex and ZCode worktrees remain at their recorded source commits. The shared checkout remains at `515b066` with its pre-existing untracked installation audit preserved.

## Remaining work

1. GitHub-hosted Windows/macOS/Linux matrix results are pending; triggering them requires a later push authorized separately by the user.
2. Twine metadata validation remains unrun because Twine is unavailable.
3. Python 3.13 remains untested; no compatibility claim or metadata upper bound was added.

No changes in this report establish Python 3.13 compatibility or authorize publishing, pushing, or merging.

## Final verdict

**PASS — ready for owner review.** The cross-platform workflow is committed locally after validation; its hash is provided in the completion message because this report is part of that content-derived commit. Remote macOS/Linux CI results remain pending.
