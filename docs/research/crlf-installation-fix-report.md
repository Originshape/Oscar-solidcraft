# Oscar CRLF and PyPI build verification report

**Status: PASS** — the Windows CRLF doctrine regression is fixed, and both the wheel and source distribution passed archive inspection and clean Python 3.11 installation smoke tests. Twine was unavailable, so its optional metadata check was not run.

## Root cause and safe TLS diagnosis

At base commit `515b066a9457bad89e961586e73014aa196cbd6d`, `doctrine._read()` decoded the text and applied the 12,000-character limit before normalizing CRLF. The Windows checkout measured 12,067 characters; truncation removed the final “How to answer” section. LF content measured 11,960 characters.

The build failure was caused by the process environment's `SSL_CERT_FILE` override:

- `SSL_CERT_FILE=C:\Users\amrut\miniconda3\Library\ssl\cacert.pem` (file exists, 230,814 bytes).
- Python's default verify path used the same file. That bundle loaded 148 CAs and did not contain the installed `Avast Web/Mail Shield Root`; the native Windows certificate store contained 192 CAs and did contain it.
- No `HTTP_PROXY`, `HTTPS_PROXY`, `ALL_PROXY`, or `NO_PROXY` variable was set. WinHTTP and Internet Settings reported direct access/no configured proxy (`ProxyEnable=0`). An Avast TLS-scanning root is installed, but the peer certificate issuer was not captured; whether Avast intercepted this particular PyPI connection is therefore undetermined.
- Windows `curl 8.23.0` using Schannel successfully verified `https://pypi.org/simple/hatchling/` and returned HTTP 200.
- `uv build` and `uv build --system-certs` failed while `SSL_CERT_FILE` remained set, with `UnknownIssuer`. Removing that override **only from the build process** and using the already trusted Windows native store succeeded: `Remove-Item Env:SSL_CERT_FILE; uv build --system-certs`.

No global certificate or proxy settings were changed. TLS verification remained enabled; no trusted-host option, insecure transport, or validation bypass was used. The installed build backend requirement was the project's declared `hatchling>=1.21`, fetched through the verified native trust path.

## Fix and exact files changed

- `.gitattributes` — `*.py text eol=lf` and `*.md text eol=lf`.
- `src/oscar_solidcraft/doctrine.py` — `_read()` now replaces `\r\n` with `\n` before stripping and measuring. The 12,000-character cap is unchanged.
- `tests/test_doctrine.py` — regression coverage for LF input, CRLF override normalization before the cap, final-section retention, existing override/disable behavior, and read-once system-prompt stability.
- `pyproject.toml` — excludes `docs/research/**` from the sdist. The first archive inspection showed the broad `docs` include was also shipping internal research reports, so this keeps those local reports out of the release archive.
- `docs/research/crlf-installation-fix-report.md` — this report.

No README or GitHub Actions workflow was modified.

## Regression tests and Windows clean clone

Baseline on the Windows checkout before the fix: `pytest -q tests/test_doctrine.py` → **1 failed, 5 passed**; the failure showed the shipped doctrine at 12,067 characters, greater than `DOCTRINE_MAX=12000`.

After the fix: `pytest -q tests/test_doctrine.py` → **8 passed**. The test converts the real doctrine bytes into a temporary CRLF override; it asserts the raw CRLF length exceeds the limit, while normalized text is retained exactly, remains within the cap, and ends with the final doctrine sentence.

Fresh clone command:

```powershell
git clone --local --branch fix/installation-doctrine-crlf --config core.autocrlf=true D:\Oscar-solidcraft D:\tmp\oscar-solidcraft-autocrlf-test
```

In that clone, `git config --get core.autocrlf` returned `true`; `git check-attr` reported `eol: lf` for the Python and doctrine Markdown files. Clone results: Markdown bytes **12,011**, CRLF pairs **0**, normalized doctrine **11,960 characters / 12,000 maximum**, final section present. `pytest -q tests/test_doctrine.py` → **8 passed**.

## Build and archive inspection

Build command (PowerShell process-local environment override only):

```powershell
Remove-Item Env:SSL_CERT_FILE -ErrorAction SilentlyContinue
uv build --system-certs
```

Tool versions: **uv 0.11.32**, **Python 3.11.15** for installation checks.

Artifacts produced:

| Artifact | Size | SHA-256 |
| --- | ---: | --- |
| `oscar_solidcraft-0.1.0-py3-none-any.whl` | 129,606 bytes | `e16856e86a22f1466a5607644414d4e4d38974c864f7e1027f107fe5fe67b85f` |
| `oscar_solidcraft-0.1.0.tar.gz` | 240,370 bytes | `acb75d80026f9e473ce5332316100eb76f570c6c6e2d154d253d3638de187c20` |

Archive inspection results:

- Wheel: 36 files, 29 Python modules, `oscar_solidcraft/doctrine/solidcraft_assistant.md` included, and `oscar_solidcraft/cli.py` included.
- Console entry point: `oscar-solidcraft = oscar_solidcraft.cli:main`.
- Metadata: `Name=oscar-solidcraft`, `Version=0.1.0`, `Requires-Python >=3.10`, `License-Expression=Apache-2.0`.
- Dependencies: `requests>=2.32.4,<3`; optional extra `pytest>=8` for `dev`.
- Wheel contains `dist-info/licenses/LICENSE` and `dist-info/licenses/NOTICE`; sdist contains root `LICENSE` and `NOTICE`.
- Sdist: 73 files, doctrine included, no `docs/research` reports, `.venv`, `node_modules`, `dist`, `.git`, `out`, or `__pycache__` paths.
- A scan of all 109 archived files for common GitHub, Stripe/OpenAI-style, and AWS credential patterns returned **zero hits**.
- `twine check dist/*` was not run because Twine is not installed; it was not installed as an extra build tool.

## Clean wheel and sdist installations

Created separate clean environments:

```powershell
uv venv --python 3.11.15 D:\tmp\oscar-wheel-verify-venv
uv venv --python 3.11.15 D:\tmp\oscar-sdist-verify-venv
Remove-Item Env:SSL_CERT_FILE -ErrorAction SilentlyContinue
uv --system-certs pip install --python D:\tmp\oscar-wheel-verify-venv\Scripts\python.exe D:\tmp\oscar-solidcraft-doctrine-crlf\dist\oscar_solidcraft-0.1.0-py3-none-any.whl
uv --system-certs pip install --python D:\tmp\oscar-sdist-verify-venv\Scripts\python.exe D:\tmp\oscar-solidcraft-doctrine-crlf\dist\oscar_solidcraft-0.1.0.tar.gz
```

Each installation resolved only the declared runtime dependency chain and installed `oscar-solidcraft==0.1.0` under Python 3.11.15. With `OSCAR_CREDENTIAL_STORE=memory` and a separate temporary `ORIGINSHAPE_HOME` per installation:

- `oscar-solidcraft --version` → `oscar-solidcraft 0.1.0`, exit 0, empty stderr.
- `oscar-solidcraft status` → signed-out status, exit 1 by design, empty stderr.
- Installed doctrine → **11,960 characters**, cap **12,000**, final section present, no truncation note.
- ACP `initialize` → exit 0, one JSON-RPC line on stdout, empty stderr, response id `1`, agent `oscar-solidcraft`.

These smoke checks passed for both the wheel and the sdist installation.

## Remaining limitations and release status

- Twine metadata validation remains unrun because Twine is unavailable. Archive metadata was inspected directly.
- This verifies local build/install behavior only; nothing was uploaded to PyPI.

The CRLF regression is resolved, artifacts build and install cleanly, package contents and metadata passed inspection, and both artifact smoke checks passed. **PyPI build verification: PASS.**