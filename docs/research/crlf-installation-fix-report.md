# Oscar doctrine CRLF installation fix report

**Status: BLOCKED** — the Windows CRLF defect is fixed and verified, but distribution builds and clean artifact installations could not be completed because the build backend could not be fetched with TLS certificate validation enabled.

## Root cause

At base commit `515b066a9457bad89e961586e73014aa196cbd6d`, `doctrine._read()` decoded doctrine bytes and immediately stripped them, then compared `len(text)` to the 12,000-character `DOCTRINE_MAX`. On a Windows checkout with CRLF, every line ending added one extra character. The installation-readiness audit measured the shipped doctrine at 12,067 characters after Windows checkout, so the final “How to answer” section was replaced by the truncation note. The normal LF checkout measured 11,960 characters.

The same issue affected files supplied through `OSCAR_DOCTRINE_FILE` because both paths use `_read()`.

## Files changed

- `.gitattributes` — forces LF checkout for `*.py` and `*.md`.
- `src/oscar_solidcraft/doctrine.py` — normalizes CRLF to LF before stripping and measuring.
- `tests/test_doctrine.py` — adds CRLF, normalized-size, final-section, and system-prompt stability regression coverage; existing LF override and disable tests remain.
- `docs/research/crlf-installation-fix-report.md` — this report.

No README or GitHub Actions workflow was changed.

## Fix and regression results

`_read()` now decodes, replaces `\r\n` with `\n`, and strips before applying the existing 12,000-character limit. The limit was not increased.

On the pre-fix Windows checkout, `pytest -q tests/test_doctrine.py` reproduced the issue: **1 failed, 5 passed**, with the shipped doctrine measuring 12,067 characters. After the fix, the focused suite passed: **8 passed**. Coverage verifies LF override behavior, a CRLF override that is longer than the cap before normalization but within it afterward, preservation of the final doctrine section, override and disable behavior, and stability of the system prompt after its first doctrine read.

## Fresh Windows clone with `core.autocrlf=true`

Created a fresh local clone from `fix/installation-doctrine-crlf` using Git's `core.autocrlf=true` setting. Git reported `eol=lf` for the Python and Markdown files. In that clone:

- Doctrine Markdown bytes: **12,011**.
- CRLF pairs in the checked-out Markdown: **0**.
- Normalized doctrine length: **11,960 characters**, within the unchanged 12,000 limit.
- Final `## How to answer` section and final sentence: present.
- Focused doctrine tests: **8 passed**.

The regression test separately exercises a CRLF `OSCAR_DOCTRINE_FILE` override, so normalization is checked even when a user-provided override uses Windows line endings.

## Wheel, sdist, and clean installation verification

The existing `pyproject.toml` declares Hatchling as the build backend, `requests>=2.32.4,<3` as the runtime dependency, the `oscar-solidcraft = oscar_solidcraft.cli:main` console entry point, and Apache-2.0 licensing with `LICENSE` and `NOTICE` files. It configures the wheel to include `src/oscar_solidcraft` and the source distribution to include `src`, `tests`, `docs`, and the listed project files.

`uv build` could not fetch `hatchling>=1.21` from PyPI: the connection failed with `UnknownIssuer`. Retrying with native/system certificate stores produced the same certificate validation failure. Certificate checks were not disabled. No wheel or sdist was produced in this worktree. Twine is not installed (`twine --version` is unavailable).

Because there are no artifacts, I could not inspect wheel/sdist contents or metadata, run `twine check`, or install either artifact into clean virtual environments. The version, signed-out status, doctrine-from-artifact, and ACP handshake checks therefore remain unverified for this branch. I cannot confirm artifact contents or claim PyPI readiness from static packaging configuration alone.

## Remaining limitations

- Resolve the local PyPI TLS trust issue, then run `uv build` and inspect both artifacts.
- Run `twine check dist/*` if Twine is available.
- Install the wheel and sdist separately into clean virtual environments and verify version, status, doctrine, and ACP startup.
- The sdist configuration includes `docs/`; the resulting archive should be inspected to confirm which documentation files it packages, including this requested report.

The F1 source fix, its regression tests, and fresh Windows clone check pass. **Overall release/package validation remains BLOCKED pending distribution build and clean installation checks.**
