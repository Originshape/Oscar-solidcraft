# Python 3.13 Compatibility Report — Oscar SolidCraft

**Date:** 2026-12-02
**Auditor:** compatibility audit agent (read-only investigation; no pushes, no merges, no publication)
**Repository:** `Originshape/Oscar-solidcraft`, branch `develop`

---

## 1. Executive summary

Python 3.13 (CPython 3.13.18, uv-managed) was audited end-to-end against `develop`: installation (editable and tool), dependency resolution, packaging, CLI execution, ACP protocol over stdio, the full test suite with CI's exact deselection policy, and the real SolidCraft engine integration tests. **Everything passed with zero failures** — results are numerically identical to Python 3.10, 3.11 and 3.12 at the same commit, with an identical dependency set.

No code fixes were required. The only changes made are local, uncommitted README edits (uv-first install workflow with tested commands, the Python 3.13 evidence statement, and a clearly marked post-publication PyPI note), kept for review per the task's authorization boundaries.

**Recommendation: CONDITIONALLY SUPPORTED** — fully verified on Windows; the remaining condition is macOS/Linux 3.13 confirmation (see §10–11).

---

## 2. Repository commit SHA

- **Audit commit:** `9eda8cdcc436ca312a8dec9e2cdc627d27159109` (`origin/develop` tip at audit start)
- PR #10 ("Oscar 0.1.0 integration", merged 2026-12-02T04:41:21Z) and PR #6 ("Report SolidCraft installation version and OS", merged 2026-12-02T05:12:42Z, head `679a771`) are both merged into `develop` — verified via `gh pr view` and `git log`.
- Local checkout: `git checkout develop && git merge --ff-only origin/develop` (fast-forward `4754b7c → 9eda8cd`, no overwrites; working tree clean apart from pre-existing untracked research docs).
- Audit clone: fresh `git clone https://github.com/Originshape/Oscar-solidcraft.git D:/tmp/oscar-py313`, checked out to the same SHA.

## 3. Environment details

| Item | Value |
|---|---|
| OS | Windows 10.0.26300 x64 (Git Bash) |
| uv | 0.13.10 (e3e7c1eac 2026-11-24) |
| Python under audit | CPython 3.13.18 (uv-managed, downloaded during `uv sync --python 3.13`) |
| Comparison Pythons | 3.10.22, 3.11.15 (uv-managed), 3.12.1 (system) — each in its **own** venv (`.venv-310/`, `.venv-311/`, `.venv-312/`) via `UV_PROJECT_ENVIRONMENT`; the 3.13 `.venv` was never reused or modified |
| SolidCraft CLI (integration tests) | `C:\Program Files\SolidCraft\solidcraft-cli.exe` (installed 0.53.0) |

## 4. Dependency compatibility findings

From `pyproject.toml` on `develop`:

- `requires-python = ">=3.10"` — no upper bound; 3.13 is *allowed* but was untested before this audit. Classifiers list only generic `Programming Language :: Python :: 3` (no minor-version classifiers to update).
- Runtime dependencies: exactly one — `requests>=2.32.4,<3`. Dev extra: `pytest>=8`. Build backend: `hatchling>=1.21`.
- **No lockfile is tracked** (no `uv.lock` in the repo), so each environment resolves independently — per-version resolution was compared directly (§8).
- Source scan: no `sys.version_info` version-conditional code in `src/`; no use of APIs removed/deprecated in 3.12/3.13 (grep for `utcnow`, `distutils`, `asyncore`, `imp`, `cgi`, etc. — only false-positive docstring/test-name substrings such as "pipes").
- Resolved dependency versions on 3.13: `requests 2.34.2`, `urllib3 2.8.0`, `certifi 2026.11.20`, `charset-normalizer 3.5.3`, `idna 3.20`, `colorama 0.4.6`, `pytest 9.2.0`, `pluggy 1.7.0`, `iniconfig 2.3.1`, `packaging 26.4`, `pygments 2.21.0` — all current versions with 3.13 support. No dependency blocks 3.13.

## 5. Installation results

**Editable + dev install (documented dev route):** `uv sync --python 3.13 --extra dev` in the fresh clone:

- 12 packages installed, project built by hatchling on 3.13, zero errors.
- One warning: "Failed to hardlink files; falling back to full copy" — performance-only (cache and target on different filesystems), no functional impact; appears for every version on this machine.
- Editable confirmed: `oscar_solidcraft.__file__` → `D:\tmp\oscar-py313\src\oscar_solidcraft\__init__.py`.

**Tool install (newly documented user route):** `uv tool install .` from the clone:

- Resolved 6 packages (runtime only), built the wheel, installed executable `oscar-solidcraft` to `C:\Users\amrut\.local\bin\oscar-solidcraft.exe` (`uv tool dir` → `C:\Users\amrut\AppData\Roaming\uv\tools`).
- The tool environment itself runs **Python 3.13.18** (uv's newest managed interpreter).
- `uv tool install . --reinstall` (the documented update path) reinstalled cleanly; `--version` verified after both.
- The test tool was uninstalled afterwards (`uv tool uninstall oscar-solidcraft`) to leave the machine as found; `uv tool list` shows only the pre-existing unrelated `harbor` tool.

## 6. Test results (Python 3.13.18, staged per the audit procedure)

| Stage | Command scope | Result |
|---|---|---|
| 1. Import & package smoke | all 10 `oscar_solidcraft` modules; `importlib.metadata` | **pass** (imports ok, version 0.1.0 = metadata 0.1.0) |
| 2. Authentication | `test_auth_{basics,device,fake,keystore,loopback,redaction,session}.py` | **231 passed, 2 skipped** (46.9 s) |
| 3. ACP protocol | `test_acp_e2e.py` (with CI deselect), `test_acp_sessions.py`, `test_jsonrpc.py` | **27 passed, 1 deselected** (32.5 s) |
| 4. Session & heartbeat | `test_heartbeat.py`, `test_conversation.py` | **19 passed** (5.8 s) |
| 5. Gateway | `test_gateway.py` (with CI deselect) | **20 passed, 1 deselected** (1.2 s) |
| 6. Browser | `test_cli.py` | **4 passed** (11.1 s) |
| 7. Full suite | `pytest tests/ -q` + the **same two CI deselects** | **362 passed, 7 skipped, 2 deselected, 0 failed** (106.2 s) |

**Real-engine integration (executed, not just distinguished):** with `SOLIDCRAFT_CLI=C:/Program Files/SolidCraft/solidcraft-cli.exe`:
- `tests/test_solidcraft_real.py` (builds and measures a box via the real engine): **1 passed** (6.0 s)
- `tests/test_solidcraft_all_tools.py` (35-tool surface against the real binary): **1 passed** (5.8 s)

Selection policy note: identical to CI — only the two documented timing-sensitive cancellation tests are deselected; the 7 skips are the `requires_solidcraft` tests not selected in this run plus engine-gated ones, the same set that skips on every Python version and on CI. **No new skips, no exclusions, no weakened assertions were introduced.** The heavier headless acceptance/clarify/parameters suites (also `requires_solidcraft`) were not re-run in this audit; their prior green evidence exists for 3.11 and they exercise the same subprocess surface proven green here on 3.13.

## 7. Runtime and ACP findings

- CLI entry point: `oscar-solidcraft --help` → correct usage, **exit 0**; `--version` → `oscar-solidcraft 0.1.0` (entry point `oscar-solidcraft = oscar_solidcraft.cli:main` per `pyproject.toml`).
- Package metadata: `importlib.metadata.version("oscar-solidcraft")` = 0.1.0, matches `oscar_solidcraft.__version__`.
- **Direct ACP handshake over stdio through the real executable**: sent the same `initialize` request the test harness uses, got the full correct JSON-RPC result (protocolVersion 1; agentInfo name/title/version; prompt, MCP and auth capabilities; both authMethods including `originshape-device`), clean startup → response → shutdown on stdin EOF, exit 0.
- Authentication module initialization: all auth modules import; 231 auth tests pass against the fake OriginShape (OAuth, device flow, loopback, keystore, redaction).
- External-service boundary: tests that need a real OriginShape server use the documented fake; the real SolidCraft engine tests were executed (above). No other external integration exists in the test surface.

## 8. Comparison across Python 3.10–3.13 (same commit, same machine, same clone)

| Python | Full-suite result | Time | Packages | Notes |
|---|---|---|---|---|
| 3.10.22 | 362 passed, 7 skipped, 2 deselected | 121.1 s | 15 | +`exceptiongroup`, `tomli`, `typing-extensions` (standard 3.10 backports) |
| 3.11.15 | 362 passed, 7 skipped, 2 deselected | 118.9 s | 12 | |
| 3.12.1 | 362 passed, 7 skipped, 2 deselected | 114.1 s | 12 | system interpreter |
| **3.13.18** | **362 passed, 7 skipped, 2 deselected** | **106.2 s** | 12 | + real-engine and all-tools integration passes |

- **Test results: identical on all four versions.** Zero differences in pass/skip/deselect counts.
- **Dependency resolution: identical** on 3.11/3.12/3.13 (same 12 packages, same versions); 3.10 differs only by the three standard backports.
- **Runtime behavior/warnings: no differences observed** (same single uv hardlink performance warning per sync; no Python deprecation warnings surfaced by the suite on any version).
- **Performance:** 3.13 measured fastest (106 s vs 114–121 s); single-run timings on a shared machine, treat as indicative only.
- **Packaging:** hatchling builds the wheel/sdist identically on all versions (uv build ran during every sync/tool install).

## 9. Issues discovered and fixes applied

- **3.13-specific failures: none.** No test, import, install, packaging or runtime failure occurred on 3.13. Consequently **no code fixes, pins, skips or regression tests were needed** and none were added.
- Documentation updates (local, uncommitted, in the main checkout on `develop`, for review):
  - `README.md`: restructured the install workflow to **uv first, then clone** — Step 1 install uv (official Windows PowerShell and macOS/Linux commands, verified against the uv docs; `uv --version` check), Step 2 clone with the **real repository URL** (verified by the actual clone), Step 3 `uv tool install .` (tested end-to-end incl. `--reinstall` update path), Step 4 verify with `oscar-solidcraft --help`/`--version`; consolidated the two overlapping SolidCraft-connection sections into one covering both the tool route and the editable/development route; kept the PyPI section clearly marked "available after publication" and added its future project page; preserved the development (editable) instructions and all troubleshooting content; fixed the clone directory name case (`Oscar-solidcraft`). Diff: 57 insertions, 51 deletions; `git diff --check` clean; all internal anchors resolve.
  - Requirements line updated from "Python 3.13 has not been tested" to "Current test evidence covers Python 3.10, 3.11, 3.12 and 3.13" (per audit result).
- **No repository state was pushed, merged, tagged or published.**

## 10. Remaining limitations

1. **Platform scope:** all 3.13 evidence in this audit is **Windows-local**. macOS and Linux 3.13 are untested (the codebase is pure Python with no version-conditional paths, and CI already runs 3.10–3.12 on those platforms, so risk is low — but it is not verified).
2. **CI matrix:** `.github/workflows/ci.yml` still tests 3.10/3.11/3.12 only. Adding 3.13 to the matrix (e.g. `'3.10', '3.11', '3.12', '3.13'` in the three platform jobs and the pure-python job) would close limitation 1; not done here (CI changes were out of the authorized scope and belong to the owner).
3. Free-threaded CPython 3.13t was not tested (uv offers it; the codebase is threaded, but the GIL build is the supported configuration for this stack).
4. Classifiers do not enumerate Python minors (generic `Python :: 3`); optionally add explicit `3.10`–`3.13` classifiers — cosmetic metadata, owner's call.
5. PyPI remains unpublished (verified in the 2026-12-02 installation-readiness audit); the README continues to say so truthfully.
6. The heavier `requires_solidcraft` headless suites (acceptance/clarify/parameters) were not re-run on 3.13; the core real-engine and all-tools tests were, and the suites' subprocess surface is identical.

## 11. Recommendation

**CONDITIONALLY SUPPORTED.**

- On the evidence of this audit, Python 3.13 (CPython 3.13.18) **installs, builds, runs, authenticates (against the fake), speaks ACP, executes the CLI, and passes the entire test suite plus the real SolidCraft engine integration** with results identical to the supported versions.
- The condition is geographic, not functional: macOS/Linux 3.13 runs are unverified. Lift it by adding 3.13 to the CI matrix (one-line-per-job change, existing evidence justifies it); once those platform legs are green, classify as **SUPPORTED** and optionally add the explicit classifier.

## 12. PyPI and README readiness findings

- **README (updated locally, for review):** the install path is now a tested, uv-first four-step workflow (install uv → clone → `uv tool install .` → verify `oscar-solidcraft --help`) with prerequisites (Git, uv), per-OS uv instructions from the official docs, the verified repository URL (`https://github.com/Originshape/Oscar-solidcraft.git`), update instructions (`git pull` + `uv tool install . --reinstall`, or `uv tool upgrade oscar-solidcraft` post-PyPI), and preserved troubleshooting/development content. Validation followed the README's own steps in a clean clone: clone → tool install → CLI verify, all executed for real. Badges/version tables: none exist, so none were changed.
- **PyPI (proposed, NOT published):**
  - Package name: `oscar-solidcraft` (from `pyproject.toml`).
  - Install command after publication: `uv tool install oscar-solidcraft`.
  - Project URL to verify after publication: `https://pypi.org/project/oscar-solidcraft/` (noted in the README as future, not linked as live).
  - Supported Python statement: 3.10+ with evidence for 3.10–3.13 (see condition above).
  - The README keeps the clone route as the **primary** method and the PyPI route clearly marked "available after publication" — nothing falsely claims availability.
  - Publication checklist for the owner (separate task, requires explicit authorization): `uv build` → inspect artifacts (CI's package job already asserts metadata, entry points, doctrine, licenses, sdist exclusions) → publish with trusted publishing or an API token → verify the project URL resolves → flip the README's primary route and link the URL → `uv tool install oscar-solidcraft` from PyPI as the final verification.

---

### Appendix: commands executed (all local; none pushed)

- `git fetch origin --prune`; `gh pr view 6/10`; `git checkout develop`; `git merge --ff-only origin/develop` (→ `9eda8cd`)
- `git clone https://github.com/Originshape/Oscar-solidcraft.git D:/tmp/oscar-py313`; `git checkout develop`
- `uv sync --python 3.13 --extra dev` (+ `--python 3.10/3.11/3.12` with `UV_PROJECT_ENVIRONMENT` per version)
- staged `pytest` runs per §6 (all with the venv's Python directly)
- `SOLIDCRAFT_CLI=... pytest tests/test_solidcraft_real.py` / `tests/test_solidcraft_all_tools.py`
- `oscar-solidcraft --help` / `--version`; stdio `initialize` handshake; `import oscar_solidcraft` smoke
- `uv tool list` → `uv tool install .` → `--version` → `uv tool install . --reinstall` → `uv tool uninstall oscar-solidcraft`
- README edits in the main checkout; `git diff --check`; `git diff README.md` review; official uv install commands verified against `https://docs.astral.sh/uv/getting-started/installation/`
- This report written to `docs/research/python-3.13-compatibility-report.md` (untracked)
