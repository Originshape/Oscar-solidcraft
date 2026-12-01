"""Open a web page in the user's browser without letting the browser touch our stdio or our process group.

Why not ``webbrowser.open``: in ACP mode our stdout is the JSON-RPC stream, and a launcher that inherits fd 1 and
prints anything (``xdg-open`` chatter, a browser's first-run message) corrupts it. SolidCraft also ends an agent by
killing its whole process group, which would take a freshly started browser with it. So the launcher gets
``/dev/null`` for stdin, stdout and stderr and its own session (``start_new_session``).

``BROWSER`` (the usual convention) names another command: ``%s`` in it is replaced by the URL, else the URL is
appended. The end-to-end tests use it to play the browser.

Only an ``http(s)`` URL without spaces or control characters is opened, and it is always one argument of a launcher
started without a shell, so no URL (from a server's metadata, say) can become a command, an option or a local file.
"""

import os
import shlex
import shutil
import subprocess
import sys
from urllib.parse import urlsplit


def is_web_url(url: object) -> bool:
    """True for an ``http://`` or ``https://`` URL with a host and nothing a launcher could read another way."""
    if not isinstance(url, str) or not url or len(url) > 8192:
        return False
    if any(ch.isspace() or not ch.isprintable() for ch in url):
        return False
    try:
        parts = urlsplit(url)
    except ValueError:
        return False
    return parts.scheme.lower() in ("http", "https") and bool(parts.hostname)


def _command(url: str) -> list[str] | None:
    custom = (os.environ.get("BROWSER") or "").strip()
    if custom:
        # webbrowser's convention: several commands separated by os.pathsep; the first is used here.
        quote = ""
        escaped = False
        end = len(custom)
        for index, char in enumerate(custom):
            if escaped:
                escaped = False
            elif char == "\\" and quote == "'":
                escaped = True
            elif quote:
                if char == quote:
                    quote = ""
            elif char in ("'", '"'):
                quote = char
            elif char == os.pathsep:
                end = index
                break
        # Windows paths use backslashes, which POSIX parsing treats as escapes. Parse the command with Windows
        # rules, then remove the quoting characters because CreateProcess receives argv values, not shell text.
        parts = shlex.split(custom[:end], posix=False)
        parts = [part[1:-1] if len(part) >= 2 and part[0] == part[-1] and part[0] in ("'", '"') else part
                 for part in parts]
        if not parts:
            return None
        if any("%s" in part for part in parts):
            return [part.replace("%s", url) for part in parts]
        return [*parts, url]
    if sys.platform == "darwin":
        return ["/usr/bin/open", url]
    if os.name == "nt":
        return None   # os.startfile below
    opener = shutil.which("xdg-open")
    return [opener, url] if opener else None


def open_detached(url: str) -> bool:
    """Start the browser on ``url``; True when a launcher was started (not a promise that a window appeared). False,
    without starting anything, for a URL that is not ``http(s)`` (``is_web_url``)."""
    if not is_web_url(url):
        return False
    try:
        command = _command(url)
    except ValueError:   # a BROWSER setting shlex cannot split (an unclosed quote)
        return False
    if command is None:
        if os.name == "nt" and not os.environ.get("BROWSER"):
            try:
                os.startfile(url)  # type: ignore[attr-defined]  # noqa: S606 - Windows only, no shell
            except OSError:
                return False
            return True
        return False
    kwargs: dict = {"stdin": subprocess.DEVNULL, "stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL,
                    "close_fds": True}
    if os.name == "nt":
        kwargs["creationflags"] = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(
            subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    else:
        kwargs["start_new_session"] = True
    try:
        subprocess.Popen(command, **kwargs)  # noqa: S603 - a fixed launcher or the user's own BROWSER, no shell
    except (OSError, ValueError):
        return False
    return True
