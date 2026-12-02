"""The assistant doctrine: the process half of Oscar's SolidCraft prompt, as a system block.

Oscar's CAD knowledge lives on the OriginShape server (ADR 0013): the server adds Oscar's prompt to every request
made with this program's sign-in. The doctrine here complements it with what the program itself can guarantee —
discover commands before calling them, report capabilities honestly, validate before claiming a result — shipped
with the program so the assistant behaves the same way whatever the server adds. It is instructions for the
model, not code: it names no command as a fact, only as a candidate the model verifies at runtime with
``find_commands``.

The text is read once per process and never changes afterwards: ``system`` must stay byte-identical for the whole
session, or every thinking block in the conversation stops matching. ``OSCAR_DOCTRINE=off`` removes the block
(baseline runs); ``OSCAR_DOCTRINE_FILE`` reads another file (an experiment). A missing or unreadable doctrine is
logged and carried as absent — the agent works without it, it never fails a turn.

The file ships in the wheel beside the package (``doctrine/solidcraft_assistant.md``).
"""

from __future__ import annotations

import os
from importlib import resources

DOCTRINE_OFF = "off"
DOCTRINE_MAX = 12000       # characters; a longer text is cut, with a note saying so
DOCTRINE_PATH = ("doctrine", "solidcraft_assistant.md")

_loaded = False
_text: str | None = None   # None once read: the doctrine is off, or could not be read


def doctrine_text() -> str | None:
    """The doctrine block's text, or ``None`` when it is off or unavailable. Never raises; the first call decides
    for the rest of the process."""
    global _loaded, _text
    if not _loaded:
        _loaded = True
        _text = _read()
    return _text


def _reset() -> None:
    """Forget the cached text (the tests re-decide with another environment)."""
    global _loaded, _text
    _loaded, _text = False, None


def _read() -> str | None:
    if os.environ.get("OSCAR_DOCTRINE", "").strip().lower() == DOCTRINE_OFF:
        return None
    try:
        override = os.environ.get("OSCAR_DOCTRINE_FILE", "").strip()
        if override:
            with open(override, "rb") as f:
                data = f.read()
        else:
            data = resources.files("oscar_solidcraft").joinpath(*DOCTRINE_PATH).read_bytes()
        text = data.decode("utf-8", errors="replace").replace("\r\n", "\n").strip()
    except (OSError, ValueError, ModuleNotFoundError) as e:
        from . import logs
        logs.log_event("doctrine", level="warning", event="unreadable", error=str(e))
        return None
    if not text:
        return None
    if len(text) > DOCTRINE_MAX:
        text = text[:DOCTRINE_MAX].rstrip() + "\n\n(The doctrine is longer than this program sends; it was cut here.)"
    return text
