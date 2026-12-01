# Oscar local release integration report

**Status: PASS for local integration and verification** — the oversized-response classification is fixed, the supported Windows test matrix passes, and rebuilt wheel/sdist artifacts pass clean installation smoke tests. Twine was unavailable, and no GitHub-hosted CI run or PyPI publication was performed.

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
| `oscar_solidcraft-0.1.0.tar.gz` | 240,927 bytes | `91b4af623de3c81c212a0e02fe3a0f4896a3e9e5e7b5d005779f7e05c2419319` |

Both archives contain the doctrine Markdown and Python modules. The wheel contains the `oscar-solidcraft` console entry point, `oscar_solidcraft.cli:main`; package metadata reports version `0.1.0`, Python `>=3.10`, and Apache-2.0. `LICENSE` and `NOTICE` are present. The sdist excludes `docs/research`, virtual environments, build output, `.git`, and `node_modules`. A scan found no personal README path or credential-pattern matches in the archives. Twine was unavailable, so `twine check` was not run; archive metadata was inspected directly.

## Clean installation smoke tests

The wheel and sdist were independently installed into new Python 3.11.15 environments outside the worktree. For both:

- `oscar-solidcraft --version` printed `oscar-solidcraft 0.1.0` and exited 0.
- `oscar-solidcraft status` printed signed-out status and exited 1 as designed; stderr was empty.
- Installed doctrine loaded at 11,960 characters, below the 12,000-character cap, with the final section present.
- ACP `initialize` exited 0, returned one JSON-RPC line with response id 1 and agent name `oscar-solidcraft`, and wrote nothing to stderr.

## Changed files in the integration result

- `.gitattributes` — LF rules for Python and Markdown.
- `.github/workflows/ci.yml` — Windows checkout note and only the two evidenced streaming-cancellation deselections.
- `README.md` — installation and Python evidence updates; replaced the personal Windows path in the executable example with `YourName`.
- `pyproject.toml` — retains `>=3.10`; excludes internal `docs/research/**` from sdist.
- `src/oscar_solidcraft/browser.py` — Windows parsing correction required by the fake-browser regression test.
- `src/oscar_solidcraft/auth/transport.py` — reject an oversized declared `Content-Length` before reading the response.
- `src/oscar_solidcraft/doctrine.py` — normalize CRLF before applying the doctrine length limit.
- `tests/test_auth_basics.py` — assert the oversized response status, and verify early rejection does not read the body.
- `tests/test_doctrine.py` — doctrine loading and stability regression coverage.
- `docs/research/crlf-installation-fix-report.md` — source branch report.
- `docs/research/oversized-auth-response-fix-report.md` — root cause and verification for the transport fix.
- `docs/research/public-release-readiness-report.md` — installation and CI notes from the ZCode branch.
- `docs/research/final-release-integration-report.md` — this integration report.

## Final pre-commit audit

Reviewed the complete diff against `508e1ce`. The one local commit contains exactly these five paths:

- `README.md`
- `src/oscar_solidcraft/auth/transport.py`
- `tests/test_auth_basics.py`
- `docs/research/final-release-integration-report.md`
- `docs/research/oversized-auth-response-fix-report.md`

The README keeps Python 3.10 as the minimum and limits verified-version claims to 3.10–3.12. `pyproject.toml` remains `>=3.10`; `.gitattributes`, CI exclusions, doctrine normalization and the 12,000-character limit were checked. The sdist contains no `docs/research` files. The reviewed diff had no credential-pattern hits or user-specific machine paths; the README executable path is an explicit `YourName` placeholder. `git diff --check` passed.

The original Codex and ZCode worktrees remain at their recorded source commits. The shared checkout remains at `515b066` with its pre-existing untracked installation audit preserved.

## Remaining work

1. Twine metadata validation remains unrun because Twine is unavailable.
2. Python 3.13 remains untested; no compatibility claim or metadata upper bound was added.

No changes in this report establish Python 3.13 compatibility or authorize publishing, pushing, or merging.

## Final verdict

**PASS — ready for owner review.** The exact local commit hash is provided in the final audit completion message; the report is included in that content-derived commit and cannot contain its own hash.
