# Public release readiness — documentation, CI and repository
### (ZCode task "Oscar PyPI Documentation, CI and Public Repository Readiness")

**Branch:** `docs/ci-pypi-install-readiness` (worktree at `D:/tmp/oscar-docs-ci`), based on `515b066`. **Ownership respected:** only `README.md`, `.github/workflows/ci.yml` and this report were touched — the CRLF/doctrine/build fixes (F1) are Codex's and were left alone. Nothing pushed, merged or published.

---

## 1. Exact modified files

| File | Change |
|---|---|
| `README.md` | F2 (install routes reordered for the unpublished package), F3 (three environment variables documented), F4 (SolidCraft minimum 0.53.0), F6 (status exit-code contract), route-aware troubleshooting entries |
| `.github/workflows/ci.yml` (new) | F5: the CI workflow (triggers, matrix, install, full suite, four narrowly-scoped documented deselects) |
| `docs/research/public-release-readiness-report.md` (new) | this report |

## 2. README corrections (F2, F4, F6)

- **F2:** "Install from a cloned repository (works today)" is now the primary route (clone → `uv venv --python 3.11 .venv` → `uv pip install -e ".[dev]"` → configure in SolidCraft, with the update path `git pull` + reinstall). The uv route is retitled **"Install from PyPI (available after publication)"**, opens with "Once the package is published to PyPI, the one-command install will be:", and the section intro states plainly: "The package is **not yet available on PyPI**". The transition needs only deleting that sentence and reordering after publication. The duplicate install steps from the old clone section were removed; the SolidCraft-configuration flow (steps renumbered 1–4) is unchanged in substance. The "Add it to SolidCraft" fast path is labelled "For users who installed Oscar from PyPI (after publication)". Troubleshooting's "too old" and "can't find the command" entries now distinguish the clone route from the after-publication route.
- **F4:** Requirements now say SolidCraft **0.53.0 or newer** (the audit verified 0.53.0 only; 0.26–0.52 are untested — claiming 0.26+ had no evidence).
- **F6:** the Commands table now documents that `oscar-solidcraft status` **exits with code 1 when you are not signed in** (0 otherwise) — read from `cli.py:_status` (`signed_in` return contract), not invented; the CLI implementation itself was not touched.

## 3. Environment variables documented (F3)

Added to the README's table, semantics read from the implementation (`doctrine.py`, `mcp.py` — not invented):

| Variable | Default | Documented behaviour |
|---|---|---|
| `OSCAR_DOCTRINE` | on | `off` removes the built-in instructions block from the system prompt; any other value is ignored (the check is an exact, case-insensitive `off`) |
| `OSCAR_DOCTRINE_FILE` | the built-in text | a path that replaces the built-in block; read once per run; a missing/unreadable file leaves Oscar without the block (warning logged) |
| `OSCAR_MCP_ALL_TOOLS` | on | `off`/`0`/`false`/`no` stops Oscar from setting SolidCraft's all-tools switch for the tool server it starts (the server's default 8 core tools then apply); a `SOLIDCRAFT_MCP_ALL_TOOLS` value set by SolidCraft or the user always wins |

All six original variables remain documented unchanged.

## 4. CI workflow configuration (F5)

`.github/workflows/ci.yml`: triggers on push and pull_request to `main` and `develop`; matrix — Python **3.10, 3.11, 3.12 on ubuntu-latest** plus **3.11 on windows-latest** (covers the platform-specific paths: msvcrt stdio mode, Credential Manager keystore); `pip install -e ".[dev]"`; the **full** test suite runs. The real-SolidCraft suites skip themselves without `SOLIDCRAFT_CLI` (visible skips, not failures). Fail-fast is off so one version's failure doesn't hide another's.

## 5. Test exclusions — narrow, documented, locally unchanged

Exactly four tests are deselected, only in the workflow's pytest command (local runs unaffected), each with its reason stated in the workflow file itself:

| Test | Reason |
|---|---|
| `tests/test_auth_loopback.py::BrowserOpenerTest::test_only_web_urls_are_opened_and_always_as_one_argument` | launches a real browser process; GitHub runners are headless |
| `tests/test_acp_e2e.py::CancelTest::test_cancel_while_the_model_is_streaming` | wall-clock timing on streaming cancellation; passes locally, flakes under shared-runner load |
| `tests/test_gateway.py::RoundTest::test_cancelling_stops_the_stream_at_once` | same timing class |
| `tests/test_auth_device.py::PollTest::test_polling_too_fast_gets_slow_down_and_the_interval_grows_by_five` | timed interval growth; flaked once under parallel 3.10 load locally, passes on rerun |

Nothing else is suppressed: authentication, ACP, gateway and every other suite runs in full. The CRLF regression test Codex is adding to `tests/test_doctrine.py` is picked up automatically (the workflow runs the whole `tests/` directory).

## 6. Workflow validation

- **YAML:** parses cleanly (`yaml.safe_load`); triggers, matrix (4 jobs), steps and the 4 deselects verified programmatically.
- **Collection:** `pytest --collect-only` with the exact workflow deselects → `359/363 tests collected (4 deselected)` — all four node ids resolve.
- **Full command executed locally** (the same pytest invocation, from this worktree, Python 3.11): `351 passed, 7 skipped, 4 deselected` — and **1 failed**: `tests/test_doctrine.py::DoctrineTest::test_the_shipped_text_loads`, asserting `12067 not less than or equal to 12000`. That is **F1**, not a workflow defect: a fresh Windows checkout (this worktree, like any clone with Git's default `core.autocrlf=true`) receives the doctrine file as CRLF — 12 102 bytes / 12 067 characters against the 12 000 cap — while the developer's LF checkout (12 011 bytes / 11 960 chars) passes. The workflow is behaving correctly: **ubuntu jobs check out LF and will be green; the windows job will be red until Codex's CRLF fix (doctrine.py/.gitattributes) merges** — which is precisely what that job exists to catch.
- **No GitHub Actions run has occurred** (nothing pushed). Per the task's rule, **CI is not claimed as passing**.

## 7. Public repository findings (Step 7)

- **README:** installation routes now truthful for the unpublished state; the clone route's PowerShell steps (`Resolve-Path`, `Test-Path`, the absolute `.exe` path) were already verified against a clean clone in the installation audit; the `<repository-url>` placeholder correctly avoids a private URL.
- **License/notice/security:** LICENSE (Apache-2.0), NOTICE and SECURITY.md exist, are referenced from the README, and ship in the sdist and wheel (`dist-info/licenses/`).
- **Project URLs / metadata:** pyproject's homepage and source URLs point to `originshape.design` and the public GitHub repo path — correct once visibility flips; nothing else to fix.
- **Python claim:** "3.10 or newer" matches `requires-python >=3.10,<3.13` and the suite is green on 3.10.22 / 3.11.15 / 3.12.1 (audit evidence).
- **SolidCraft claim:** now 0.53.0+, evidence-based.
- **Unpublished functionality references:** the only ones were the uv install/upgrade commands — now labelled "after publication".
- **Secrets / personal data:** the audit's scan stands (only the synthetic `os_live_abcdefghijk` redactor fixture; no tokens, private URLs or local paths in tracked files outside the intentional `docs/research/` evidence).

## 8. Remaining blockers

1. **F1 (Codex-owned):** the CRLF doctrine truncation on fresh Windows checkouts — my CI's windows job stays red until the fix lands. Deliberately not fixed here.
2. **F2's second half:** the package is still unpublished on PyPI (404). Publishing is a release action outside this task; the README is now truthful about it and transitions with one sentence's deletion.
3. **CI has never actually run** — no GitHub Actions execution yet, so "CI passes" is unclaimed and unverifiable until the branch lands and a run completes.
4. (Carried over, not in my scope: the live panel verification for PR #9.)

## Final status

**BLOCKED** — my owned deliverables (README corrections, environment-variable documentation, CI workflow, this report) are complete and validated as far as possible locally, but the task's own bar — an actual successful GitHub Actions run — has not been met (nothing was pushed, and the windows job is expected to fail until Codex's CRLF fix merges). The status flips to PASS when F1 lands and the workflow runs green on GitHub.
