"""The activity log: JSON lines in ``$ORIGINSHAPE_HOME/oscar-solidcraft/logs/oscar.log``.

Adapted from Oscar for FreeCAD's ``turnlog.py``. Never stdout: stdout carries the ACP JSON-RPC stream, and every
other line there would corrupt it. Never stderr either, except one warning when the log itself cannot be written:
SolidCraft shows an agent's last stderr lines to the user.

Each line is ``{"ts", "kind", "level", "pid", <fields>}``. ``OSCAR_LOG_LEVEL`` (``debug``, ``info`` (default),
``warning``, ``error``) drops quieter lines. The file rotates at 5 MB (``oscar.log`` -> ``oscar.log.1`` ...,
three generations kept, so the folder stays under 20 MB). Several Oscar processes append to the same file (one per
SolidCraft design tab); ``pid`` tells them apart.

Payload discipline: names, sizes and outcomes, never prompts, tool payloads or keys. As a safety net, every string
value is scrubbed before it is written (``clean_text``): values under credential-looking field names are masked, every
token this process has handled and anything shaped like a key (``context_guard``), the secret parameters of a URL
(``code=``, ``state=``, ``*token=`` ...), email addresses and the home folder are replaced, and long strings are
clipped. The folder is the user's only (0700) and so is the file (0600).
"""

import json
import os
import re
import sys
import threading
import time

from . import context_guard, identity

LOG_NAME = "oscar.log"
ROTATE_BYTES = 5 * 1024 * 1024      # rotate when oscar.log reaches this size
KEEP_ROTATED = 3                    # oscar.log.1 .. oscar.log.N are kept
MAX_VALUE_CHARS = 4000              # longer string values are clipped (a log line is not a transcript)
LEVELS = {"debug": 10, "info": 20, "warning": 30, "error": 40}
_REDACT_KEYS = frozenset({
    "api_key", "apikey", "authorization", "access_token", "refresh_token", "id_token", "token",
    "password", "passwd", "secret", "client_secret", "bearer", "cookie", "x-api-key",
    # OriginShape sign-in: PKCE verifier, device and authorization codes, refresh payloads
    "code_verifier", "device_code", "authorization_code", "refresh", "user_code",
})

_LOCK = threading.Lock()
_WARNED = False


def log_dir() -> str:
    """The log folder (created, user only). Resolved on every call, so ``ORIGINSHAPE_HOME`` applies at once."""
    return identity.private_dir(identity.logs_dir())


def log_path() -> str:
    return os.path.join(log_dir(), LOG_NAME)


def _threshold() -> int:
    name = (os.environ.get(identity.ENV_LOG_LEVEL) or "info").strip().lower()
    return LEVELS.get(name, LEVELS["info"])


# A URL parameter that carries a secret (an OAuth code or state, a token, a verifier): its value never reaches the log.
_URL_SECRET = re.compile(r"(?i)([?&#;](?:code|state|[a-z_]*token|code_verifier|device_code|client_secret|api_?key|"
                         r"key|password|secret)=)[^&#\s\"'<>]*")
_EMAIL = re.compile(r"[A-Za-z0-9._%+\-]{1,64}@[A-Za-z0-9\-]{1,63}(?:\.[A-Za-z0-9\-]{1,63})+")


def clean_text(text: str) -> str:
    """``text`` as it may appear in the log or on stderr: credentials, URL secrets, email addresses and the home
    folder replaced, at most ``MAX_VALUE_CHARS`` characters."""
    if len(text) > MAX_VALUE_CHARS:
        text = text[:MAX_VALUE_CHARS] + f"...[+{len(text) - MAX_VALUE_CHARS} chars]"
    text = context_guard.redact(text)
    text = _URL_SECRET.sub(r"\1[redacted]", text)
    text = _EMAIL.sub("[email]", text)
    home = os.path.expanduser("~")
    if len(home) > 1 and home in text:
        text = text.replace(home, "~")
    return text


def _scrub(value, depth: int = 0):
    """Mask credential-looking keys and clean every string (``clean_text``), recursively (depth-limited)."""
    if isinstance(value, str):
        return clean_text(value)
    if depth >= 4:
        return value if isinstance(value, (int, float, bool, type(None))) else "[nested]"
    if isinstance(value, dict):
        return {k: ("[redacted]" if isinstance(k, str) and k.lower() in _REDACT_KEYS and value[k] not in (None, "")
                    else _scrub(v, depth + 1)) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_scrub(v, depth + 1) for v in value]
    if isinstance(value, (int, float, bool, type(None))):
        return value
    return clean_text(str(value))   # what json.dumps(default=str) would write, cleaned first


def _rotate_if_needed(path: str) -> None:
    """Shift ``oscar.log`` -> ``.1`` -> ``.2`` ... once it is ``ROTATE_BYTES`` or larger. Never raises."""
    try:
        if os.path.getsize(path) < ROTATE_BYTES:
            return
    except OSError:
        return
    try:
        for i in range(max(KEEP_ROTATED, 1), 0, -1):
            src = path if i == 1 else f"{path}.{i - 1}"
            if os.path.exists(src):
                os.replace(src, f"{path}.{i}")
    except OSError:
        pass  # another process rotated first, or the file is locked (Windows): keep appending


def _warn_once(message: str) -> None:
    global _WARNED
    if _WARNED:
        return
    _WARNED = True
    try:
        sys.stderr.write(f"oscar-solidcraft: the log cannot be written ({message})\n")
    except Exception:  # noqa: BLE001
        pass


def log_event(kind: str, *, level: str = "info", **fields) -> None:
    """Append one event line; a failure never breaks the caller."""
    if LEVELS.get(level, 20) < _threshold():
        return
    try:
        body = {k: v for k, v in fields.items() if k not in ("ts", "kind", "level", "pid")}
        entry = {"ts": time.strftime("%Y-%m-%dT%H:%M:%S"), "kind": str(kind), "level": level, "pid": os.getpid(),
                 **_scrub(body)}   # field names are this program's own; only values need scrubbing
        line = json.dumps(entry, default=str) + "\n"
        with _LOCK:
            path = log_path()
            _rotate_if_needed(path)
            with identity.private_open(path, "a", encoding="utf-8") as f:
                f.write(line)
    except Exception as e:  # noqa: BLE001 - logging must never raise
        _warn_once(type(e).__name__)


def _last_lines(path: str, n: int) -> list[bytes]:
    """The last ``n`` non-empty lines of ``path`` as bytes (oldest first); ``[]`` when unreadable."""
    if n <= 0:
        return []
    try:
        with open(path, "rb") as f:
            f.seek(0, os.SEEK_END)
            pos = f.tell()
            data = b""
            while pos > 0 and data.count(b"\n") <= n:
                step = min(65536, pos)
                pos -= step
                f.seek(pos)
                data = f.read(step) + data
    except OSError:
        return []
    rows = data.split(b"\n")
    if pos > 0:
        rows = rows[1:]  # the first row is a partial line
    return [r for r in rows if r.strip()][-n:]


def tail(limit: int = 40) -> list[dict]:
    """The most recent ``limit`` events, oldest first (diagnostics and tests), across the rotated files."""
    try:
        base = log_path()
    except OSError:
        return []
    names = [base] + [f"{base}.{i}" for i in range(1, max(KEEP_ROTATED, 1) + 1)]
    events: list[dict] = []
    for name in names:
        rows = _last_lines(name, limit - len(events))
        parsed = []
        for row in rows:
            try:
                item = json.loads(row.decode("utf-8", "replace"))
            except ValueError:
                continue
            if isinstance(item, dict):
                parsed.append(item)
        events = parsed + events
        if len(events) >= limit:
            break
    return events[-limit:] if limit > 0 else []
