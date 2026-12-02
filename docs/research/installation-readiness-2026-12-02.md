# Oscar for SolidCraft — Installation Readiness Audit
### (Master prompt "Complete Installation Readiness Audit", Phases 1–12; report per Phase 12)

**Date:** 2026-12-02 (audit run 2026-12-01 evening) · **Auditor environment:** Windows 10 x64, uv 0.13.10, Python 3.10.22 / 3.11.15 / 3.12.1, SolidCraft 0.53.0, Oscar 0.1.0 @ `515b066` (branch `feature/assistant-upgrade`). **No source, packaging, workflow or documentation files were modified** — every proposed fix below awaits approval. Nothing committed, pushed or published. All isolated test environments live in `D:\tmp\install-audit\`; the user's venvs, credentials and `~/.originshape` were never touched (every smoke run pointed `ORIGINSHAPE_HOME` at an isolated folder).

---

## Route table

| Route | Environment | Result | Evidence |
|---|---|---|---|
| uv tool installation | Windows | **BLOCKED** | `https://pypi.org/pypi/oscar-solidcraft/json` → **404**; the package is not published on PyPI. `uv tool install oscar-solidcraft` cannot succeed on any platform. |
| uv tool installation | Linux | **BLOCKED** | same 404 (platform-independent) |
| uv tool installation | macOS | **BLOCKED** | same 404 |
| Editable installation | Windows | **PASS with one defect** | Clean clone of `515b066` + `uv venv --python 3.11 .venv` + `uv pip install --python .venv\Scripts\python.exe -e ".[dev]"`: install OK, `oscar-solidcraft.exe` present, `--version` → `oscar-solidcraft 0.1.0`, signed-out `status` correct (exit 1 by design), ACP stdio handshake clean (one JSON-RPC line in, one out, no trailing stdout, no stderr), editable import resolves to the clone's `src/`. **Defect:** the doctrine loads truncated (12 067 > the 12 000 cap) because the fresh clone checks the Markdown out with CRLF — see finding F1 |
| Editable installation | Linux | **UNVERIFIED** (runtime) | No Linux machine and no CI. Static review: all platform-specific code is guarded (`os.name`/`sys.platform` around msvcrt, CredWriteW, security-tool, xdg-open); the suite is platform-neutral (fakes only). Documented commands match Unix conventions (`.venv/bin/python`) |
| Editable installation | macOS | **UNVERIFIED** (runtime) | same; keystore ships a macOS `security -i` backend and `browser.py` an `open` path, both selected by capability checks |
| Wheel installation | Supported platforms | **PASS** | Built `oscar_solidcraft-0.1.0-py3-none-any.whl` (uv build, wheel-from-sdist); contents verified: 36 files incl. `oscar_solidcraft/doctrine/solidcraft_assistant.md` ✓, `doctrine.py` ✓, `entry_points.txt` (`oscar-solidcraft = oscar_solidcraft.cli:main`) ✓, METADATA 2.5 with Apache-2.0 + LICENSE/NOTICE in `dist-info/licenses/` ✓. Installed into a clean 3.11 venv: 5/5 smoke checks (version, status, help, doctrine 11 960 chars, ACP handshake). Dependencies: `requests` only — nothing undeclared |
| Source distribution | Supported platforms | **PASS** | `oscar_solidcraft-0.1.0.tar.gz`: 78 files — `src` (with doctrine), `tests`, `docs`, LICENSE/NOTICE/SECURITY.md, README, pyproject. Installed into a second clean venv: same 5/5 smoke results |
| SolidCraft integration | SolidCraft 0.53.0 (desktop, Windows) | **PASS** (live evidence 2026-12-01) | agent registered in `app.ron` (`agents` entry, custom ACP command, `ai_permissions: all`); Test button (two `session/new` events with `mcpServers: []` in `oscar.log`); Assistant-panel connection with the `solidcraft-app` MCP server; **browser OriginShape sign-in succeeded**; model selection (`origin1`/`origin1-super` via `session/new`); credit display in the status label; disconnect/reconnect (process stop at 14:58 + new session); SolidCraft restart (three server starts across the day); multiple design tabs (one agent process per session). **Pending:** the scripted 5-prompt live parameter run (never executed). **UNVERIFIED:** device-code sign-in live (covered by the test suite against the fake only) |
| Browser authentication | Windows + real account | **PASS** | successful sign-in 2026-12-01 (marker + a day of successful token refreshes in `oscar.log`); credentials in Windows Credential Manager; `signed-in.json` contains no secrets |
| Device authentication | — | **UNVERIFIED** (live) | implemented and suite-tested against the RFC-8628 fake (backoff, slow_down, states); never run against the real server |
| Upgrade workflow | — | **BLOCKED** | `uv tool upgrade` needs a published predecessor (none exists). The developer update path (`git pull` + reinstall `-e`) is the same mechanics as the verified editable route |

**Python claim:** verified on **3.10.22, 3.11.15 and 3.12.1** — the full in-process suite (352 tests, the three documented environment-flaky tests deselected; one device-poll timing flake on 3.10 that passes on rerun) is green on all three. `requires-python = ">=3.10,<3.13"` is consistent with the source (`X | Y` annotations, no 3.11-only syntax found).

## Exact commands and key output

```
uv --version                        → uv 0.13.10
curl pypi.org/pypi/oscar-solidcraft/json → 404
uv build                            → dist/oscar_solidcraft-0.1.0-py3-none-any.whl (129 571 B)
                                       dist/oscar_solidcraft-0.1.0.tar.gz (282 684 B)
uv venv --python 3.11 wheel-venv && uv pip install … .whl
oscar-solidcraft --version          → oscar-solidcraft 0.1.0 (rc 0)
oscar-solidcraft status             → Version/Server/Credentials/Signed-in: no (rc 1, by design)
python -c "…doctrine.doctrine_text()" → LEN 11960, "# How Oscar works…"
ACP smoke: initialize line → {"id":1,"result":{"agentInfo":{"name":"oscar-solidcraft"…}}}; trailing stdout empty; stderr empty
git clone --branch feature/assistant-upgrade <local repo> clone; uv venv --python 3.11 .venv; uv pip install -e ".[dev]"
clone doctrine load                 → LEN 12067 → truncated (finding F1)
py310 / py312 venvs + full in-process suite → 352 passed, 2 skipped each
```

Build artifacts: `dist/oscar_solidcraft-0.1.0-py3-none-any.whl`, `dist/oscar_solidcraft-0.1.0.tar.gz` (not committed; `dist/` is git-ignored). Missing dependencies or resources: none. Build-isolation failures: none.

## Findings (the fix list — every item awaits approval; none implemented)

**F1 — BLOCKER (Windows source installs): a fresh Windows clone truncates the doctrine.**
The committed `src/oscar_solidcraft/doctrine/solidcraft_assistant.md` is 12 011 bytes with LF and loads as 11 960 characters — under the 12 000 cap. A clean clone with Git's Windows default `core.autocrlf=true` checks it out with CRLF: 12 102 bytes, 12 067 characters — **over the cap, so `doctrine_text()` truncates it and appends the "was cut here" note** (verified in the clean clone: the final section, "How to answer", is lost). The developer checkout never saw this because its file kept LF on disk. Every Windows user following the README's clone route gets a silently degraded doctrine.
*Fix (minimal, one line):* in `src/oscar_solidcraft/doctrine.py` `_read()`, normalize before measuring — `text = data.decode("utf-8", errors="replace").replace("\r\n", "\n").strip()`. This also fixes user-supplied `OSCAR_DOCTRINE_FILE` files saved with CRLF by Windows editors. *Belt-and-braces (optional):* a `.gitattributes` with `*.md text eol=lf`. *Test:* extend `tests/test_doctrine.py` with a CRLF-written override file that must load untruncated.

**F2 — BLOCKER (all platforms): the README's recommended install route cannot work until the package is published.**
`uv tool install oscar-solidcraft` is the first, "recommended" instruction; PyPI returns 404. A new user on Thursday following the README top-down fails at step one (the clone route is documented, but second). The `uv tool upgrade` line and the "too old" troubleshooting entry have the same dependency.
*Fix (choose one):* (a) publish 0.1.0 to PyPI before Thursday (a release action, outside this audit's scope); or (b) until publishing exists, reorder the README: "Run from a cloned repository" first, the uv route marked "available once the package is published". Exact file: `README.md` (Install section, lines ~15–31).

**F3 — the three new environment variables are undocumented.**
`OSCAR_DOCTRINE`, `OSCAR_DOCTRINE_FILE` and `OSCAR_MCP_ALL_TOOLS` exist and are tested (off/override/leave-the-choice behaviors all verified in the suite) but the README's environment-variable table lists only the original six. Exact file: `README.md` (Environment variables table). All documented variables themselves were verified: `OSCAR_API_URL` (wins over `login --api-url`, suite-tested), `ORIGINSHAPE_HOME` (isolated-home smoke: logs and files landed under it), `OSCAR_CREDENTIAL_STORE` (`memory` used throughout the smoke battery; `file`/`keychain` suite-tested), `OSCAR_CREDENTIAL_FILE`, `OSCAR_LOG_LEVEL`, `BROWSER` (suite-tested).

**F4 — the SolidCraft "0.26 or newer" claim is UNVERIFIED below 0.53.0.**
Everything tested in this audit ran against 0.53.0. The doctrine's candidate command ids (`find_commands`, `call_command`, `batch`…), the all-tools env var, and the workflow reports all target 0.53.0; the 0.26-era tool surface used different tool names (`list_commands`, `execute`). The ACP handshake itself (protocol version 1) is version-tolerant and `SOLIDCRAFT_MCP_ALL_TOOLS` is inert on servers that don't read it — but nothing has been *tested* on 0.26–0.52, and no older binary is available here without touching the installed app. *Recommendation (decision needed, not silently changed):* claim "SolidCraft 0.53.0 or newer" in the README Requirements, or test an older version before Thursday. Exact file: `README.md` line 9.

**F5 — no CI (related to the pending question from earlier today).**
The repository has no GitHub Actions workflows at all (verified: no `.github/`, zero workflows on the remote, no checks on PR #9). A public repo with no checks means the CRLF bug (F1) — which a Windows CI runner would have caught — and the timing-flaky tests stay invisible. *Proposed:* the `ci.yml` I offered earlier (push/PR, Python 3.10–3.12 matrix, the three flaky tests skipped when `CI` is set), now also covering the F1 regression test.

**F6 — minor, informational.**
`oscar-solidcraft status` exits 1 while signed out — by design (`cli.py:_status` tracks `signed_in`), script-friendly; worth one line in the README's Commands table if users are expected to script it. No undocumented behaviour otherwise: the CLI surface matches the README's command table.

## Public repository readiness (Phase 11)

- **README commands and paths:** correct and complete for the clone route (PowerShell `Resolve-Path`/`Test-Path` instructions verified against the clean clone; the uv route blocked by F2). The `git clone <repository-url>` placeholder correctly avoids a private URL.
- **pyproject metadata:** complete (name, description, authors, URLs, Apache-2.0 expression, license files, entry point, extras `dev`).
- **LICENSE / NOTICE / SECURITY.md / CHANGELOG.md / .gitignore:** all present and shipped in the sdist; LICENSE and NOTICE also in the wheel's `dist-info/licenses/`.
- **Secrets scan:** the only pattern hit in tracked files is the deliberately synthetic `os_live_abcdefghijk` redactor fixture in `tests/test_auth_basics.py:311` — no real tokens, keys or private URLs anywhere (checked all tracked files including the committed `out/` evidence artifacts, which contain only fake-gateway data).
- **Local paths / personal information:** none in tracked files outside `docs/research/` (the audit trail, which is intentional evidence).
- **Internal artifacts in distributions:** the wheel contains only package code + the doctrine + metadata; the sdist adds tests/docs — standard and clean.
- **Incorrect claims:** F4 (SolidCraft 0.26+) is the one version claim without evidence.

## Authentication and credential storage (Phase 7, from live evidence + suite)

Browser sign-in: **PASS live** (real account, 2026-12-01; a full day of successful refreshes since). Credential persistence: **PASS** (Credential Manager on Windows; `signed-in.json` marker secret-free; log scrubbing verified in `logs.py` and by tests). Permissions: private dirs/files (0600/0700 semantics) suite-tested. Keychain integration: per-OS backends with auto/file/memory fallbacks — suite-tested; Windows verified live. Revocation/expiry: suite-tested (revoked-token paths, refresh rotation, one silent 401 retry). Server-unavailable: suite-tested. Login/logout/status CLI: suite-tested; `status` live-verified in the isolated smoke. Device-code: suite-tested, live UNVERIFIED. **The user's real credentials were never read, written or overwritten by this audit** — all smoke runs used isolated homes and memory storage.

## Final decision

**READY AFTER THE LISTED FIXES.**

The program itself installs, starts and speaks ACP correctly from every buildable artifact (wheel, sdist, editable) on the tested platform and all three supported Pythons; the integration with SolidCraft 0.53.0 is live-proven. What stands between the repository and a clean Thursday for a *new* user: **F1** (Windows clones ship a truncated doctrine — one-line fix), **F2** (the recommended install route 404s until the package is published — publish or reorder the README), **F4** (the 0.26+ claim has no evidence — restate or test), and ideally **F5** (CI so these stay fixed). All fixes are small, none require architecture changes, and none have been applied: they await approval per the audit's rules.

*Recommended fixes applied in this order:* F1 (code, with test) → F3 (README table) → F4 (README claim, after the version decision) → F2 (README order or PyPI publication) → F5 (CI workflow).
