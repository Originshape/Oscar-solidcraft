"""Where the OriginShape API lives (``api_url()``), and the URL rules every auth request follows.

Adapted from Oscar for FreeCAD (``oscar/auth/config.py``): FreeCAD's settings store is replaced by this program's own
``settings.json``.

The order is: ``OSCAR_API_URL`` (tests, a local stack), then the server saved by ``oscar-solidcraft login --api-url``
(``$ORIGINSHAPE_HOME/oscar-solidcraft/settings.json``, key ``api_url``), then ``https://app.originshape.design``. It
is read at call time and never cached at import, so a changed setting applies to the next request.

OriginShape has one public address: the app, ``app.originshape.design``. It serves the API's paths as well
(``/.well-known``, ``/oauth``, ``/auth``, ``/v1``: the web app forwards them to the API), so the browser sign-in, the
tokens, the account and the gateway all live on the origin the user signs in on. A retired address
(``RETIRED_API_URLS``, never served) reads as the default.

Tokens only travel encrypted. An ``http://`` URL is accepted for loopback hosts only (a local stack on
``http://localhost:8210``); any other plain-http URL, a URL carrying a user name or password, a host name with a
character no DNS name has (``\\``, ``%`` ...: URL parsers disagree on those, so the host Oscar checks could differ from
the host ``requests`` connects to), or one Oscar cannot parse raises ``InvalidServerURL``.
"""

import ipaddress
import json
import os
import re
import tempfile
from collections.abc import Callable
from urllib.parse import SplitResult, urlsplit, urlunsplit

from .. import fsretry as _fsretry
from .. import identity
from .transport import InvalidServerURL

DEFAULT_API_URL = "https://app.originshape.design"
RETIRED_API_URLS = frozenset({"https://api.originshape.design"})
ENV_API_URL = "OSCAR_API_URL"
SETTING_SERVER = "api_url"
_DEFAULT_PORTS = {"http": 80, "https": 443}
_HOST_NAME = re.compile(r"[a-z0-9_](?:[a-z0-9_-]*[a-z0-9_])?(?:\.[a-z0-9_](?:[a-z0-9_-]*[a-z0-9_])?)*\.?")


def settings() -> dict:
    """``settings.json`` as a dict; ``{}`` when it is missing or unreadable (never an error: it only holds choices)."""
    try:
        with open(identity.settings_path(), encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def saved_server() -> str:
    value = settings().get(SETTING_SERVER)
    return value.strip() if isinstance(value, str) else ""


def save_settings(change: Callable[[dict], None]) -> None:
    """Write ``settings.json`` with what ``change`` did to its content, whole or not at all. Raises ``OSError``."""
    data = settings()
    change(data)
    path = identity.settings_path()
    folder = os.path.dirname(path)
    identity.private_dir(folder)
    fd, tmp = tempfile.mkstemp(prefix=".settings.", suffix=".tmp", dir=folder)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=1, sort_keys=True)
        _fsretry.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def save_server(url: str | None) -> None:
    """Remember ``url`` (normalised) as the server, or forget it (``None`` or the default address). Raises
    ``InvalidServerURL`` for a URL tokens must not be sent to, and ``OSError`` when the file cannot be written."""
    canonical = normalise_url(url) if url else ""

    def change(data: dict) -> None:
        if canonical and canonical != DEFAULT_API_URL:
            data[SETTING_SERVER] = canonical
        else:
            data.pop(SETTING_SERVER, None)

    save_settings(change)


def configured_url() -> str:
    """The server setting as typed, before validation: the environment, the saved server, or the default."""
    env = (os.environ.get(ENV_API_URL) or "").strip()
    if env:
        return env
    return saved_server() or DEFAULT_API_URL


def api_url() -> str:
    """The OriginShape API root to use now, normalised (``https://host[:port][/path]``, no trailing slash); a retired
    address is the default. Raises ``InvalidServerURL`` for a URL tokens must not be sent to."""
    return normalise_url(configured_url())


def settings_dir() -> str:
    """The folder of the credential file fallback and the refresh lock. Always set (see ``identity``)."""
    return identity.app_dir()


# -- URL rules ----------------------------------------------------------------------------------------------

def is_loopback_host(host: str) -> bool:
    """True for ``localhost`` and loopback IP literals (``127.0.0.0/8``, ``::1``)."""
    name = (host or "").strip().lower().rstrip(".")
    if name == "localhost":
        return True
    try:
        return ipaddress.ip_address(name).is_loopback
    except ValueError:
        return False


def _plain_host(host: str) -> bool:
    """True for an IP literal or an ASCII DNS name (letters, digits, ``-``, ``_``, dots between labels)."""
    try:
        ipaddress.ip_address(host)
        return True
    except ValueError:
        return len(host) <= 253 and _HOST_NAME.fullmatch(host) is not None


def _split(url: object, what: str) -> tuple[SplitResult, str, int | None]:
    """``(parts, scheme, port)`` of a URL Oscar may use, or ``InvalidServerURL``. Never echoes a user name,
    password, path or query in the message."""
    text = url.strip() if isinstance(url, str) else ""
    if not text:
        raise InvalidServerURL(f"The {what} is empty.")
    if any(ch.isspace() or not ch.isprintable() for ch in text):
        raise InvalidServerURL(f"The {what} contains spaces or control characters.")
    try:
        parts = urlsplit(text)
        port = parts.port   # raises ValueError for a port that is not a number in range
    except ValueError:      # also an unbalanced IPv6 bracket
        parts, port = None, -1
    scheme = parts.scheme.lower() if parts is not None else ""
    if parts is None or port == -1 or scheme not in _DEFAULT_PORTS or not parts.hostname:
        raise InvalidServerURL(f"The {what} is not a valid http(s) URL.")
    if "@" in parts.netloc:
        raise InvalidServerURL(f"The {what} must not contain a user name or password.")
    if not _plain_host(parts.hostname):
        raise InvalidServerURL(f"The {what} has a host name Oscar cannot use.")
    if scheme == "http" and not is_loopback_host(parts.hostname):
        raise InvalidServerURL(f"The {what} must use https:// (plain http is allowed for localhost only, so tokens "
                               f"never travel unencrypted): http://{parts.hostname}", code="insecure_url")
    return parts, scheme, port


def _netloc(host: str, port: int | None, scheme: str) -> str:
    host = host.lower()
    if ":" in host:   # an IPv6 literal goes back into brackets
        host = f"[{host}]"
    if port is None or port == _DEFAULT_PORTS[scheme]:
        return host
    return f"{host}:{port}"


def normalise_url(url: str, *, what: str = "OriginShape server URL") -> str:
    """An API root in canonical form: scheme and host in lower case, the default port dropped, no trailing slash,
    no query or fragment (so two spellings of one server compare equal, and ``issuer`` checks are exact). A retired
    address (``RETIRED_API_URLS``) is the default, here so that every session, catalog and metadata cache keyed by a
    server URL keys it under the address that is served. Raises ``InvalidServerURL``."""
    parts, scheme, port = _split(url, what)
    if parts.query or parts.fragment:
        raise InvalidServerURL(f"The {what} must not contain '?' or '#'.")
    canonical = urlunsplit((scheme, _netloc(parts.hostname, port, scheme), parts.path.rstrip("/"), "", ""))
    return DEFAULT_API_URL if canonical in RETIRED_API_URLS else canonical


def browser_url(url: str, *, what: str) -> str:
    """A URL Oscar may open in the browser or post to (authorize page, device page, account links, endpoints):
    https, or http on a loopback host. The query is kept (an endpoint may carry one), the fragment is dropped."""
    parts, scheme, port = _split(url, what)
    return urlunsplit((scheme, _netloc(parts.hostname, port, scheme), parts.path or "/", parts.query, ""))


def origin(url: str) -> tuple[str, str, int]:
    """``(scheme, host, port)`` with the default port filled in."""
    parts = urlsplit(url)
    scheme = parts.scheme.lower()
    return scheme, (parts.hostname or "").lower(), parts.port or _DEFAULT_PORTS.get(scheme, 0)


def same_origin(a: str, b: str) -> bool:
    """True when ``a`` and ``b`` share scheme, host and port."""
    try:
        return origin(a) == origin(b)
    except ValueError:
        return False
