"""tests/support/isolation.py - keep every test away from the user's real data.

Adapted from Oscar for FreeCAD's ``tests/support/isolation.py``. ``conftest.py`` calls ``isolate_process()`` before any
test module imports ``oscar_solidcraft``. It is idempotent and process-wide: one temporary sandbox per test process,
removed at exit. Inside it: ``HOME``, ``ORIGINSHAPE_HOME`` (sign-in files, marker, logs), the in-memory credential
store (never the real keychain), an unroutable API URL (no test reaches a real OriginShape server) and a ``BROWSER``
that does nothing (no test opens a real browser). Subprocesses inherit all of it.
"""

import atexit
import os
import shutil
import tempfile

_ROOT: str | None = None


def sandbox_root() -> str:
    """The sandbox directory (created on first use)."""
    return isolate_process()


def isolate_process() -> str:
    global _ROOT
    if _ROOT:
        return _ROOT
    _ROOT = tempfile.mkdtemp(prefix="oscar_solidcraft_test_")
    atexit.register(shutil.rmtree, _ROOT, ignore_errors=True)
    env = os.environ
    env["HOME"] = os.path.join(_ROOT, "home")
    os.makedirs(env["HOME"], exist_ok=True)
    env["ORIGINSHAPE_HOME"] = os.path.join(_ROOT, "originshape")
    env["OSCAR_CREDENTIAL_STORE"] = "memory"        # never the real keychain or a credential file
    env["OSCAR_API_URL"] = "http://127.0.0.1:9"     # unroutable: no test reaches a real OriginShape server
    env["OSCAR_LOG_LEVEL"] = "debug"                # every log line is written (and checked for secrets)
    env["BROWSER"] = "true"                         # a sign-in that forgot its fake browser opens nothing
    env.pop("OSCAR_CREDENTIAL_FILE", None)
    return _ROOT


def fresh_dir(prefix: str = "t_") -> str:
    """A new empty directory inside the sandbox."""
    return tempfile.mkdtemp(prefix=prefix, dir=isolate_process())
