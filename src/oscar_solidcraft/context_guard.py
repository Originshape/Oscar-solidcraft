"""What the model may see from this computer: credentials are redacted before text enters the conversation.

Adapted from Oscar for FreeCAD's ``context_guard.py`` (the redaction half; the FreeCAD message helpers are not
needed here). The turn passes the user's text and every SolidCraft tool result through ``redact`` once, when it
enters the history, so the history stays append-only (an edit to an earlier turn would break prompt caching and the
model's signed thinking).

* Every credential this process has handled is redacted by value: the OriginShape access and refresh tokens
  (``auth.transport.TokenSet`` and ``auth.keystore.StoredCredential`` register them).
* Common key and token formats are redacted by shape: Anthropic, OpenAI, OriginShape, Stripe, Google, AWS, GitHub
  and Slack keys, JWTs, private keys. A tool result that happens to print a settings file shows the model
  ``[redacted credential]``, so a prompt injection cannot get it to repeat the secret.
"""

from __future__ import annotations

import re
import threading
from typing import Any

REDACTED = "[redacted credential]"
_PATTERNS = (
    r"sk-ant-[A-Za-z0-9_\-]{20,}",                                   # Anthropic
    r"\bsk-(?:proj-|svcacct-|or-v1-)?[A-Za-z0-9_\-]{32,}",           # OpenAI, OpenRouter and similar
    r"\bos_live_[A-Za-z0-9_\-]{20,}",                                # OriginShape personal API keys
    r"\b(?:sk|rk)_(?:live|test)_[A-Za-z0-9]{16,}",                   # Stripe
    r"\bwhsec_[A-Za-z0-9+/=]{16,}",
    r"\bGOCSPX-[A-Za-z0-9_\-]{20,}",                                 # Google OAuth client secrets
    r"\bAIza[0-9A-Za-z_\-]{35}",                                     # Google API keys
    r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b",                                # AWS access key IDs
    r"\bgh[pousr]_[A-Za-z0-9]{36,}",                                 # GitHub
    r"\bgithub_pat_[A-Za-z0-9_]{22,}",
    r"\bxox[abprs]-[A-Za-z0-9\-]{10,}",                              # Slack
    r"\bgsk_[A-Za-z0-9]{32,}",                                       # Groq
    r"\beyJ[A-Za-z0-9_\-]{8,}\.eyJ[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]{8,}",   # JWTs (OriginShape access tokens)
    # The body as base64 only: a bounded character class can't backtrack across the rest of the text.
    r"-----BEGIN [A-Z ]{0,40}PRIVATE KEY-----[A-Za-z0-9+/=\s]{0,20000}-----END [A-Z ]{0,40}PRIVATE KEY-----",
)
# Shorter values are not redacted by value: too likely to occur in ordinary text by chance.
MIN_SECRET_LENGTH = 16
# Remembered secrets kept at most (each token refresh adds one): the oldest are dropped first, long expired.
MAX_REMEMBERED = 512

_lock = threading.Lock()
_known: dict[str, None] = {}  # insertion-ordered: the oldest first
_compiled: tuple[frozenset[str], re.Pattern[str]] | None = None


def remember(secret: Any) -> None:
    """Redact ``secret`` from everything sent to the model for the rest of this process (values shorter than
    ``MIN_SECRET_LENGTH`` are ignored)."""
    if not isinstance(secret, str):
        return
    value = secret.strip()
    if len(value) >= MIN_SECRET_LENGTH:
        with _lock:
            _known.pop(value, None)
            _known[value] = None
            while len(_known) > MAX_REMEMBERED:
                del _known[next(iter(_known))]


def forget_all() -> None:
    """Drop every remembered secret (tests)."""
    global _compiled
    with _lock:
        _known.clear()
        _compiled = None


def _pattern() -> re.Pattern[str]:
    global _compiled
    with _lock:
        known = frozenset(_known)
        if _compiled is None or _compiled[0] != known:
            literals = [re.escape(value) for value in sorted(known, key=len, reverse=True)]
            _compiled = (known, re.compile("|".join([*literals, *_PATTERNS])))
        return _compiled[1]


def redact(text: str) -> str:
    """``text`` with every credential replaced by ``REDACTED``."""
    if not text:
        return text
    return _pattern().sub(REDACTED, text)
