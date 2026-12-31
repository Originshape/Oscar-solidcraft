"""Who this program is to OriginShape, and where it keeps its files.

Every name that differs from Oscar for FreeCAD lives here, so the ported sign-in code (``auth/``) reads its identity
from one place. Two of these are not cosmetic:

* ``KEYCHAIN_SERVICE``: with FreeCAD's name, this program would read FreeCAD's refresh token. That token belongs to
  the ``oscar-freecad`` client, so refreshing it as ``oscar-solidcraft`` fails and signs the user out of both apps.
* ``app_dir()`` is always set. The credential file fallback and the cross-process refresh lock both live there, and
  SolidCraft runs one Oscar process per design tab, all sharing one rotating refresh token.

Folders: ``$ORIGINSHAPE_HOME`` (default ``~/.originshape``) is shared by OriginShape's programs; ours is
``$ORIGINSHAPE_HOME/oscar-solidcraft/``, read at call time so tests can point it elsewhere. Every folder this program
creates is readable by the user only (``private_dir``), and so is every file it writes there (``private_open``):
the log names servers and outcomes, the credential file holds a refresh token. On Windows the mode bits mean little;
the folders live in the user's profile, whose permissions already keep other users out.
"""

import os
import stat

from . import __version__

APP_ID = "oscar-solidcraft"
APP_TITLE = "Oscar for SolidCraft"
HOST_APP = "SolidCraft"
CLIENT_ID = "oscar-solidcraft"                    # the OAuth client registered on the server
SCOPE = "oscar:chat oscar:account offline_access"
KEYCHAIN_SERVICE = "Oscar for SolidCraft"         # NOT "Oscar for FreeCAD" (see the module docstring)
DEVICE_NAME_FALLBACK = "SolidCraft"               # the "connected devices" name when the host name is unusable
RESULT_APP = "solidcraft"                          # ?app= on the website's sign-in result page
UPDATE_COMMAND = "uv tool upgrade oscar-solidcraft"

ENV_HOME = "ORIGINSHAPE_HOME"
ENV_LOG_LEVEL = "OSCAR_LOG_LEVEL"


def user_agent() -> str:
    return f"Oscar-SolidCraft/{__version__}"


def originshape_home() -> str:
    """``$ORIGINSHAPE_HOME``, else ``~/.originshape`` (absolute)."""
    value = (os.environ.get(ENV_HOME) or "").strip()
    return os.path.abspath(os.path.expanduser(value or os.path.join("~", ".originshape")))


def app_dir() -> str:
    """This program's folder: credentials fallback, refresh lock, settings, marker and logs."""
    return os.path.join(originshape_home(), APP_ID)


def logs_dir() -> str:
    return os.path.join(app_dir(), "logs")


def marker_path() -> str:
    """``signed-in.json``: SolidCraft's agent list shows "login found" when it exists. It never holds a secret."""
    return os.path.join(app_dir(), "signed-in.json")


def settings_path() -> str:
    """``settings.json``: the server chosen with ``oscar-solidcraft login --api-url``, and each account's answer about
    sharing its chats (``sharing``)."""
    return os.path.join(app_dir(), "settings.json")


def _ours(path: str) -> bool:
    mine = app_dir()
    return path == mine or path.startswith(mine + os.sep)


def private_dir(path: str) -> str:
    """Create ``path`` (and any missing parent) as a folder only the user can open (0700), and return it.

    A folder that already exists keeps its mode, unless it is this program's own (``app_dir()`` or below): that one is
    tightened to 0700, because an older version, or a lax umask, may have made it readable by others. A folder the
    user chose elsewhere (``OSCAR_CREDENTIAL_FILE`` in their home, say) is never changed."""
    path = os.path.abspath(path)
    missing: list[str] = []
    probe = path
    while not os.path.isdir(probe):
        missing.append(probe)
        parent = os.path.dirname(probe)
        if parent == probe:
            break
        probe = parent
    for folder in reversed(missing):
        try:
            os.mkdir(folder, 0o700)
        except FileExistsError:
            pass
    if os.name != "nt" and _ours(path):
        try:
            if stat.S_IMODE(os.stat(path).st_mode) & 0o077:
                os.chmod(path, 0o700)
        except OSError:
            pass
    return path


def private_open(path: str, mode: str = "a", **kwargs):
    """``open(path, mode)`` for a file only the user may read (created 0600). ``mode`` is ``"a"``, ``"w"``, ``"ab"``
    or ``"wb"``."""
    flags = os.O_WRONLY | os.O_CREAT | (os.O_APPEND if mode.startswith("a") else os.O_TRUNC)
    flags |= getattr(os, "O_BINARY", 0) if "b" in mode else 0
    fd = os.open(path, flags, 0o600)
    try:
        return os.fdopen(fd, mode, **kwargs)
    except BaseException:
        os.close(fd)
        raise
