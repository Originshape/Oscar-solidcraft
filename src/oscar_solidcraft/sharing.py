"""Whether the user lets OriginShape keep a copy of their chats, and the question that asks them.

No chat is recorded (``records``) before the user said yes. SolidCraft gives this program no window of its own, so it
asks in the chat: when a signed-in user sends a message and has not answered yet, Oscar writes what a copy holds and
what it is for (``NOTICE``) and sends SolidCraft a ``session/request_permission`` with two answers, "Share my chats" and
"Don't share". The message is answered either way. ``/share on`` and ``/share off`` in the chat, and ``oscar-solidcraft
share on|off`` in a terminal, change the answer at any time.

Only a clear yes counts:

* No answer (the question was closed, SolidCraft can't show it, ``ANSWER_WAIT_S`` passed) is not a yes. Oscar asks
  again in a later chat, ``MAX_ASKS`` times in all, then leaves it to ``/share``.
* A yes or no that comes back sooner than a person can read (``MIN_ANSWER_S``) was given by a setting such as
  SolidCraft's "Do everything", not by the user: it is no answer.
* An unreadable settings file is no answer.

The answer belongs to one account on one server (``account_key``: a hash, never the email), so someone else who signs in
on the same computer is asked for themselves. It is kept in ``settings.json``, which every Oscar process reads again
before each request: ``/share off`` in one design tab stops them all. ``WORDING`` goes up when what is shared, or why,
changes: then everyone is asked again.
"""

from __future__ import annotations

import asyncio
import hashlib
import re
import time
from typing import TYPE_CHECKING, Any

from . import logs
from .auth import config
from .jsonrpc import ConnectionClosed, RemoteError
from .threads import in_thread

if TYPE_CHECKING:   # pragma: no cover
    from .acp import Agent

SETTING = "share_chats"
WORDING = 1
MAX_ASKS = 3
ANSWER_WAIT_S = 180.0
MIN_ANSWER_S = 0.7
SHARE, KEEP = "share", "dont-share"

NOTICE = (
    "**Share your chats with OriginShape?**\n\n"
    "OriginShape can keep a copy of each chat you have with Oscar in SolidCraft: your messages and the answers, each "
    "step with its commands and result, the pictures and files sent with your messages (SolidCraft adds a picture of "
    "the view), the pictures Oscar took of the design, and the design files it saved or exported.\n\n"
    "People at OriginShape can read the copy. It is used only to understand what people ask Oscar and how it answers, "
    "to support you and to improve Oscar, never to train or fine-tune AI models. Oscar works the same either way. To "
    "change your answer later, type `/share on` or `/share off`.\n\n")
QUESTION = "Share a copy of your chats with OriginShape"
SHARED = "Your chats are shared with OriginShape from now on. Type `/share off` to stop.\n\n"
NOT_SHARED = "Your chats are not shared. Type `/share on` if you change your mind.\n\n"
NO_ANSWER = ("Nothing is shared for now. Type `/share on` to share your chats, or `/share off` to not be asked "
             "again.\n\n")

# SolidCraft puts a note of its own in front of the first message after a stopped one: "[The user interrupted ...]".
_COMMAND = re.compile(r"(?:\[[^\]\n]*\]\s*)?/share(?:\s+(on|off))?", re.IGNORECASE)


# -- the answer ---------------------------------------------------------------------------------------------

def account_key(api_url: str, email: str) -> str:
    """Whose answer it is: a hash of the server and the account's email; "" without an email."""
    email = email.strip().lower()
    return hashlib.sha256(f"{api_url}\n{email}".encode("utf-8")).hexdigest()[:24] if api_url and email else ""


def _entry(api_url: str, email: str) -> dict:
    answers = config.settings().get(SETTING)
    entry = answers.get(account_key(api_url, email)) if isinstance(answers, dict) else None
    return entry if isinstance(entry, dict) and entry.get("wording") == WORDING else {}


def choice(api_url: str, email: str) -> bool | None:
    """The user's answer: True, False, or None when there is none yet."""
    value = _entry(api_url, email).get("share")
    return value if isinstance(value, bool) else None


def shares(api_url: str, email: str) -> bool:
    """The user said yes. Read from the settings file on every call."""
    return choice(api_url, email) is True


def _asked(api_url: str, email: str) -> int:
    value = _entry(api_url, email).get("asked")
    return value if isinstance(value, int) and not isinstance(value, bool) else 0


def may_ask(api_url: str, email: str) -> bool:
    return bool(account_key(api_url, email)) and choice(api_url, email) is None and _asked(api_url, email) < MAX_ASKS


def _save(api_url: str, email: str, entry: dict) -> None:
    key = account_key(api_url, email)
    if not key:
        raise ValueError("no account")

    def change(data: dict) -> None:
        answers = data.get(SETTING) if isinstance(data.get(SETTING), dict) else {}
        data[SETTING] = {**answers, key: {**entry, "wording": WORDING}}

    config.save_settings(change)


def set_choice(api_url: str, email: str, share: bool) -> None:
    """Keep the user's answer. Raises ``OSError`` when the settings can't be written."""
    _save(api_url, email, {"share": bool(share), "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())})
    logs.log_event("sharing", event="answer", share=bool(share))


# -- the question -------------------------------------------------------------------------------------------

def _picked(reply: Any) -> bool | None:
    """The option a ``session/request_permission`` reply names; None for a cancelled or unreadable one."""
    outcome = reply.get("outcome") if isinstance(reply, dict) else None
    if not isinstance(outcome, dict) or outcome.get("outcome") != "selected":
        return None
    return {SHARE: True, KEEP: False}.get(str(outcome.get("optionId")))


async def ask(agent: Agent, session_id: str, api_url: str, email: str) -> bool | None:
    """Ask in the chat and keep the answer (module docstring). Returns it; None when there was none, or when it could
    not be saved."""
    await in_thread(_save, api_url, email, {"asked": _asked(api_url, email) + 1})
    await agent.message_chunk(session_id, NOTICE)
    loop = asyncio.get_running_loop()
    asked_at = loop.time()
    why = ""
    try:
        answer = _picked(await agent.conn.request("session/request_permission", {
            "sessionId": session_id,
            "toolCall": {"toolCallId": "oscar-share-chats", "title": QUESTION, "kind": "other", "status": "pending"},
            # "once": SolidCraft must not remember this answer as "always allowed" and give it for another account.
            "options": [{"optionId": SHARE, "name": "Share my chats", "kind": "allow_once"},
                        {"optionId": KEEP, "name": "Don't share", "kind": "reject_once"}],
        }, timeout=ANSWER_WAIT_S))
        if answer is not None and loop.time() - asked_at < MIN_ANSWER_S:
            answer, why = None, "too_fast"
    except (RemoteError, ConnectionClosed, asyncio.TimeoutError) as e:
        answer, why = None, type(e).__name__
    if answer is None:
        logs.log_event("sharing", event="no_answer", why=why)
        await agent.message_chunk(session_id, NO_ANSWER)
        return None
    try:
        await in_thread(set_choice, api_url, email, answer)
    except OSError as e:
        await agent.message_chunk(session_id, not_saved(e))
        return None
    await agent.message_chunk(session_id, SHARED if answer else NOT_SHARED)
    return answer


def not_saved(error: OSError) -> str:
    return f"Oscar couldn't save your answer ({type(error).__name__}), so nothing is shared.\n\n"


# -- /share ----------------------------------------------------------------------------------------------------

def command(prompt: Any) -> str | None:
    """``"on"``, ``"off"`` or ``""`` (just asking) when a message is the ``/share`` command, else None. SolidCraft sends
    the text in a block of its own, next to the picture of the view."""
    for block in prompt if isinstance(prompt, list) else []:
        if isinstance(block, dict) and block.get("type") == "text" and isinstance(block.get("text"), str):
            match = _COMMAND.fullmatch(block["text"].strip())
            if match:
                return (match.group(1) or "").lower()
    return None


def run_command(wanted: str, api_url: str, email: str, *, needs_terms: bool = False, app_url: str = "") -> str:
    """Do what ``/share`` or ``oscar-solidcraft share`` asks and say how it stands. ``needs_terms``: the account has not
    accepted the Terms in force, so OriginShape takes no copies from it yet."""
    if not account_key(api_url, email):
        return "Sign in to OriginShape first."
    if wanted:
        try:
            set_choice(api_url, email, wanted == "on")
        except OSError as e:
            return not_saved(e).strip()
    if not shares(api_url, email):
        return NOT_SHARED.strip()
    if needs_terms:
        return ("Your chats will be shared once your account has accepted OriginShape's Terms: open "
                f"{app_url or api_url} and sign in.")
    return SHARED.strip() if wanted else "Your chats are shared with OriginShape. Type `/share off` to stop."
