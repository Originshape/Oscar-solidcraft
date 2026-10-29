"""The errors this agent reports to SolidCraft, and the one rule they all follow.

SolidCraft treats ANY JSON-RPC error whose code is -32000 or whose message contains "auth" (case-insensitive) as
"sign-in needed": it drops the session and shows the sign-in box (acp_client.rs:116). "OAuth", "author",
"Unauthorized" and a URL with ``/oauth/`` in it all contain "auth". So:

* ``SignInRequired`` is the only error with code -32000, and the only one whose message may say anything at all.
* Every other ``AgentError`` passes its message through ``safe_message``, which rewrites any word or link holding
  "auth". Gateway texts, MCP failures and Python exceptions all reach SolidCraft only through here.

Codes for the other errors follow the ACP rule that implementation errors stay outside -32768..-32000: HTTP-like
positive numbers (402 out of credits, 403 account, 426 too old, 429 busy, 502 unreachable ...).
"""

import re

SIGN_IN_REQUIRED = -32000
METHOD_NOT_FOUND = -32601
INVALID_PARAMS = -32602
INTERNAL_ERROR = -32603

# Words that hold "auth", in the plain words SolidCraft users should see instead.
_WORDS = {
    "auth": "sign-in", "oauth": "sign-in", "oauth2": "sign-in",
    "authentication": "sign-in", "authenticate": "sign in", "authenticated": "signed in",
    "authenticating": "signing in", "unauthenticated": "not signed in",
    "authorization": "permission", "authorisation": "permission", "authorize": "allow", "authorise": "allow",
    "authorized": "allowed", "authorised": "allowed", "unauthorized": "not allowed", "unauthorised": "not allowed",
    "author": "creator", "authors": "creators", "authored": "written", "authority": "issuer",
    "authorities": "issuers", "authentic": "genuine", "authenticity": "genuineness",
}
_URL = re.compile(r"[A-Za-z][A-Za-z0-9+.-]*://[^\s<>\"')\]]+")
_WORD = re.compile(r"[A-Za-z0-9_]*auth[A-Za-z0-9_]*", re.IGNORECASE)
_FALLBACK = "Oscar ran into a problem. Try again in a moment."


def _url(match: re.Match) -> str:
    """A link whose text holds "auth" keeps only its origin (``https://host``), or goes when the host has it too."""
    url = match.group(0)
    if "auth" not in url.lower():
        return url
    origin = re.match(r"[A-Za-z][A-Za-z0-9+.-]*://[^/?#\s]+", url)
    if origin and "auth" not in origin.group(0).lower():
        return origin.group(0)
    return "(link removed)"


def _word(match: re.Match) -> str:
    word = match.group(0)
    replacement = _WORDS.get(word.lower(), "sign-in")
    return replacement.capitalize() if word[:1].isupper() else replacement


def safe_message(text: object, *, limit: int = 600) -> str:
    """``text`` as a message SolidCraft will not mistake for "sign-in needed": no "auth" anywhere, one line of
    printable text, at most ``limit`` characters."""
    value = " ".join("".join(ch if ch.isprintable() else " " for ch in str(text or "")).split())
    value = _URL.sub(_url, value)
    value = _WORD.sub(_word, value)
    if "auth" in value.lower():   # cannot happen after the two passes; a guard, not a path
        value = _FALLBACK
    value = value[:limit].strip()
    return value or _FALLBACK


class AgentError(Exception):
    """A JSON-RPC error for SolidCraft. The message is made safe at construction (see the module docstring)."""

    def __init__(self, code: int, message: str, data: object = None):
        self.code = int(code)
        self.message = message if code == SIGN_IN_REQUIRED else safe_message(message)
        self.data = data
        super().__init__(self.message)

    def to_dict(self) -> dict:
        error = {"code": self.code, "message": self.message}
        if self.data is not None:
            error["data"] = self.data
        return error


class SignInRequired(AgentError):
    """-32000: SolidCraft shows its sign-in box (and resends the message once the user has signed in)."""

    def __init__(self, message: str = "Sign in to OriginShape to use Oscar."):
        super().__init__(SIGN_IN_REQUIRED, message)


class InvalidParams(AgentError):
    def __init__(self, message: str):
        super().__init__(INVALID_PARAMS, message)


class MethodNotFound(AgentError):
    def __init__(self, method: str):
        super().__init__(METHOD_NOT_FOUND, f"Method not found: {method}")
