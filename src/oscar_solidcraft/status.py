"""What the user sees of the account: SolidCraft's status label, and the "signed-in" marker file.

* The label is the small text under the Assistant panel's Connect button (``_auth/status_update``):
  ``you@example.com · 42.5 credits``, plus `` · update available`` when the server knows a newer release, and
  `` · on <host>`` when the server is not OriginShape's own (``OSCAR_API_URL`` or ``login --api-url``), so a
  server someone else set up never passes for the real one.
* ``signed-in.json`` (``$ORIGINSHAPE_HOME/oscar-solidcraft/``) is written after every sign-in and removed after every
  sign-out, including one the server caused (a refresh refused). SolidCraft's agent list reads "login found" from
  its existence alone. It holds ``{"api_url", "signed_in_at"}``: never a secret, and no email address (the file is
  not ours alone to read: anything that looks for "login found" may open it).

``install_hooks()`` connects both to ``auth.session.on_change``. The ACP agent adds a listener so that a sign-out it
did not ask for (another process signed out, the grant was revoked) also updates the label.
"""

from __future__ import annotations

import json
import os
import tempfile
import threading
import time
from collections.abc import Callable
from typing import Any

from . import __version__, fsretry, identity, logs
from .auth import account, config, session
from .auth.account import AccountSnapshot
from .auth.transport import host_of

SIGNED_OUT_LABEL = "Not signed in to OriginShape"
_listeners: list[Callable[[dict], None]] = []
_lock = threading.Lock()


def format_credits(value: float) -> str:
    """``42.5 credits``, ``1 credit``, ``1,234 credits``: at most one decimal."""
    rounded = round(float(value), 1)
    text = f"{rounded:,.1f}"
    if text.endswith(".0"):
        text = text[:-2]
    return f"{text} credit" if rounded == 1 else f"{text} credits"


def _server_note(api_url: str | None) -> str:
    """`` · on <host>`` for a server that is not OriginShape's own, else ``""``."""
    if not api_url or api_url == config.DEFAULT_API_URL:
        return ""
    return f" · on {host_of(api_url)}"


def signed_out_label(api_url: str | None = None) -> str:
    return SIGNED_OUT_LABEL + _server_note(api_url)


def label(snapshot: AccountSnapshot | None, current: str = __version__, api_url: str | None = None) -> str:
    """The status label for an account snapshot (None: signed out) of the server at ``api_url``."""
    if snapshot is None:
        return signed_out_label(api_url)
    who = snapshot.email or "Signed in"
    if snapshot.suspended:
        state = "account suspended"
    elif snapshot.waitlisted:
        state = "waiting for approval"
    else:
        state = format_credits(snapshot.credits_balance)
    text = f"{who} · {state}"
    update = account.client_update(snapshot, current)
    if update == "required":
        text += " · update required"
    elif update == "available":
        text += " · update available"
    return text + _server_note(api_url)


# -- the marker ---------------------------------------------------------------------------------------------

def read_marker() -> dict | None:
    try:
        with open(identity.marker_path(), encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def write_marker(api_url: str) -> None:
    """Create or update the marker (keeping ``signed_in_at`` for the same server). Never raises."""
    with _lock:
        previous = read_marker() or {}
        same = previous.get("api_url") == api_url
        data = {"api_url": api_url,
                "signed_in_at": previous.get("signed_in_at") if same and previous.get("signed_in_at")
                else time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
        if data == previous:
            return
        path = identity.marker_path()
        try:
            identity.private_dir(os.path.dirname(path))
            fd, tmp = tempfile.mkstemp(prefix=".signed-in.", suffix=".tmp", dir=os.path.dirname(path))
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(data, f, indent=1)
            fsretry.replace(tmp, path)
        except OSError as e:
            logs.log_event("marker", level="warning", event="write_failed", error=type(e).__name__)


def remove_marker(api_url: str | None = None) -> None:
    """Remove the marker (only when it names ``api_url``, if given: a sign-out from another server leaves it)."""
    with _lock:
        current = read_marker()
        if api_url is not None and current is not None and current.get("api_url") not in (None, api_url):
            return
        try:
            os.remove(identity.marker_path())
        except FileNotFoundError:
            pass
        except OSError as e:
            logs.log_event("marker", level="warning", event="remove_failed", error=type(e).__name__)


# -- the hook -----------------------------------------------------------------------------------------------

def add_listener(listener: Callable[[dict], None]) -> None:
    with _lock:
        _listeners.append(listener)


def remove_listener(listener: Callable[[dict], None]) -> None:
    with _lock:
        if listener in _listeners:
            _listeners.remove(listener)


def _on_change(payload: str) -> None:
    try:
        event: Any = json.loads(payload)
    except ValueError:
        return
    if not isinstance(event, dict):
        return
    api_url = event.get("api_url") or ""
    if event.get("signed_in"):
        write_marker(api_url)
    else:
        remove_marker(api_url)
    with _lock:
        listeners = list(_listeners)
    for listener in listeners:
        try:
            listener(event)
        except Exception:  # noqa: BLE001 - a listener must never break signing in or out
            pass


def install_hooks() -> None:
    """Point ``auth.session.on_change`` here (idempotent)."""
    session.on_change = _on_change
