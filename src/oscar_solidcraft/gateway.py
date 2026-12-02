"""One model round through OriginShape's metered gateway: the request, the streamed answer, and its errors.

``POST {api}/v1/llm/anthropic/v1/messages`` with the user's OriginShape access token (``Authorization: Bearer``,
one silent refresh and retry on a 401, from the ported ``auth.session``). The body is Anthropic's Messages format
and the answer is Anthropic's SSE stream, relayed byte for byte by the gateway. The gateway also adds Oscar's
SolidCraft prompt and the ``oscar_guide`` tool (ADR 0013): nothing here knows about them.

* ``SseParser`` turns bytes into ``(event, data)`` pairs, whatever the chunk boundaries.
* ``MessageBuilder`` turns those into the assistant message (thinking blocks with their signatures, redacted
  thinking, text, tool calls) and reports text and thinking as they arrive.
* ``complete()`` runs one round with the retry rules: 5xx, network and ``overloaded_error`` up to twice with back-off;
  429 after ``Retry-After`` (at most 20 s, twice). A ``RetryBudget`` shared by every round of one prompt caps the
  retries of the whole prompt as well (``PROMPT_RETRIES``), so a flaky connection cannot turn 60 rounds into 180
  requests. Everything else becomes an ``AgentError`` with a message SolidCraft shows as is (never "auth" in it, see
  ``errors``), or ``SignInRequired`` when the sign-in has ended. A 400 saying a thinking block's signature no longer
  matches its conversation is ``ThinkingRejected``: the turn can recover from it.
* A stream is at most ``MAX_STREAM_BYTES``, and one event at most ``MAX_EVENT_BYTES``: a server that sends more is
  cut off (``invalid_stream``, not retried).

Thinking is requested with ``display: "summarized"``. On Opus 5.5 / Sonnet 5.5 the default is ``"omitted"``: thinking
blocks then arrive with empty text, and so does the text the model writes between tool calls. Summaries are streamed
to SolidCraft as thoughts.

The HTTP exchange is blocking (``requests``) and runs on a daemon thread; cancelling the awaiting task shuts the
socket, so a stopped turn stops being billed at once.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import re
import socket
import threading
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

import requests

from . import __version__, identity, logs
from .auth import config, transport
from .auth.session import AuthSession
from .auth.transport import AuthError, AuthUnavailable, Reply, SignedOut
from .errors import AgentError, SignInRequired
from .jsonrpc import depth_ok

GATEWAY_PATH = "/v1/llm/anthropic/v1/messages"
ANTHROPIC_VERSION = "2023-06-01"
CONNECT_TIMEOUT_S = 10.0
READ_TIMEOUT_S = 300.0         # the longest silence between two bytes (the gateway pings while the model thinks)
MAX_ERROR_BODY = 256 * 1024
MAX_RETRIES = 2                # for 5xx / network / overloaded
MAX_RATE_RETRIES = 2           # for 429
PROMPT_RETRIES = 6             # every retry of one prompt, all rounds together
MAX_EVENT_BYTES = 16 * 1024 * 1024    # one SSE event (a tool call's input arrives in many small deltas)
MAX_STREAM_BYTES = 64 * 1024 * 1024   # one round's stream (128K output tokens are well under 8 MB)
MAX_RETRY_AFTER_S = 20.0
BACKOFF_S = (1.0, 3.0)
DROPPED_NOTE = "\n\n(connection dropped, trying again)\n\n"
THINKING = {"type": "adaptive", "display": "summarized"}
# How Anthropic's 400 says a thinking block no longer matches the conversation it came from (the gateway passes the
# message through): an earlier message, the system prompt or the tool set changed under it.
_SIGNATURE_PHRASES = ("signature in thinking block", "bound to a different conversation")
SIGNED_OUT_MESSAGE = "Your OriginShape sign-in has ended. Sign in again."
UNREACHABLE_MESSAGE = "Oscar couldn't reach the model service. Try again in a moment."

_HEADER_TOKEN = re.compile(r"[^A-Za-z0-9._-]")


# -- request ------------------------------------------------------------------------------------------------

def project_id(session_id: str) -> str:
    """``x-oscar-project``: the first 32 hex digits of the session id's SHA-256 (no meaning leaks)."""
    return hashlib.sha256(session_id.encode("utf-8")).hexdigest()[:32]


def client_header(host_version: str) -> str:
    """``x-oscar-client``: ``oscar-solidcraft/<v>+solidcraft-<SolidCraft v>``, no spaces (the server's analytics
    drops values with spaces)."""
    ours = f"{identity.APP_ID}/{__version__}"
    host = _HEADER_TOKEN.sub("", host_version or "")[:40]
    return f"{ours}+solidcraft-{host}" if host else ours


def request_headers(session_id: str, host_version: str) -> dict[str, str]:
    return {
        "Content-Type": "application/json",
        "Accept": "text/event-stream",
        "Accept-Encoding": "identity",          # a compressed stream would arrive in bursts, not as it is written
        "anthropic-version": ANTHROPIC_VERSION,
        "User-Agent": identity.user_agent(),
        "x-oscar-client": client_header(host_version),
        "x-oscar-session": session_id,
        "x-oscar-project": project_id(session_id),
    }


def request_body(model: str, max_tokens: int, system: list[dict], tools: list[dict], messages: list[dict]) -> dict:
    body: dict[str, Any] = {"model": model, "max_tokens": max_tokens, "stream": True,
                            "thinking": dict(THINKING), "system": system, "messages": messages}
    if tools:
        body["tools"] = tools
    return body


def encode_body(body: dict) -> bytes:
    """The request body as sent (the turn checks its size before sending)."""
    return json.dumps(body, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


# -- the stream ---------------------------------------------------------------------------------------------

class SseParser:
    """Server-sent events (the WHATWG rules Anthropic's stream needs): ``event:`` and ``data:`` lines, a blank line
    ends an event, ``:`` starts a comment, CRLF or LF. Feed bytes as they come; complete events come out. An event
    (or a line) longer than ``MAX_EVENT_BYTES`` raises ``StreamError``."""

    def __init__(self) -> None:
        self._buffer = b""
        self._event = ""
        self._data: list[str] = []
        self._size = 0

    def feed(self, chunk: bytes) -> list[tuple[str, str]]:
        self._buffer += chunk
        if len(self._buffer) > MAX_EVENT_BYTES:
            raise StreamError("invalid_stream", "a line of the stream was too long")
        events: list[tuple[str, str]] = []
        while True:
            newline = self._buffer.find(b"\n")
            if newline < 0:
                break
            raw, self._buffer = self._buffer[:newline], self._buffer[newline + 1:]
            line = raw.rstrip(b"\r").decode("utf-8", "replace")
            if not line:
                if self._data or self._event:
                    events.append((self._event or "message", "\n".join(self._data)))
                self._event, self._data, self._size = "", [], 0
                continue
            if line.startswith(":"):
                continue
            name, _, value = line.partition(":")
            value = value[1:] if value.startswith(" ") else value
            if name == "event":
                self._event = value
            elif name == "data":
                self._size += len(value)
                if self._size > MAX_EVENT_BYTES:
                    raise StreamError("invalid_stream", "an event of the stream was too long")
                self._data.append(value)
        return events


class StreamError(Exception):
    """An ``error`` event in the stream, or a stream that ended before ``message_stop``."""

    def __init__(self, error_type: str, message: str):
        super().__init__(message)
        self.error_type = error_type
        self.message = message


@dataclass
class AssistantMessage:
    content: list[dict]
    stop_reason: str
    usage: dict = field(default_factory=dict)
    bad_inputs: set[str] = field(default_factory=set)   # ids of tool calls whose input was not a JSON object


class MessageBuilder:
    """Rebuilds the assistant message from stream events. ``on_text`` / ``on_thinking`` get each delta."""

    def __init__(self, on_text: Callable[[str], None] | None = None,
                 on_thinking: Callable[[str], None] | None = None):
        self._on_text = on_text
        self._on_thinking = on_thinking
        self.blocks: dict[int, dict] = {}
        self._json: dict[int, list[str]] = {}
        self._closed: set[int] = set()
        self.stop_reason = ""
        self.usage: dict = {}
        self.finished = False
        self.streamed = False   # whether any text or thinking reached the user

    def handle(self, event: str, data: str) -> None:
        try:
            payload = json.loads(data) if data else {}
        except (ValueError, RecursionError):
            return
        if not isinstance(payload, dict) or not depth_ok(payload):   # nothing deeper than MAX_DEPTH enters the history
            return
        kind = payload.get("type") or event
        if kind == "message_start":
            message = payload.get("message") if isinstance(payload.get("message"), dict) else {}
            self._usage(message.get("usage"))
        elif kind == "content_block_start":
            index, block = payload.get("index"), payload.get("content_block")
            if isinstance(index, int) and isinstance(block, dict):
                block = dict(block)
                if block.get("type") == "tool_use":
                    block["input"] = {}
                    self._json[index] = []
                self.blocks[index] = block
        elif kind == "content_block_delta":
            self._delta(payload.get("index"), payload.get("delta") or {})
        elif kind == "content_block_stop":
            index = payload.get("index")
            if not isinstance(index, int):
                return
            block = self.blocks.get(index)
            if block is not None and block.get("type") == "tool_use":
                text = "".join(self._json.get(index, []))
                try:
                    block["input"] = json.loads(text) if text.strip() else {}
                except (ValueError, RecursionError):
                    block["input"] = {}
                    block["_bad_input"] = True
                if not isinstance(block["input"], dict) or not depth_ok(block["input"]):
                    block["input"], block["_bad_input"] = {}, True
            self._closed.add(index)
        elif kind == "message_delta":
            delta = payload.get("delta") or {}
            if isinstance(delta.get("stop_reason"), str):
                self.stop_reason = delta["stop_reason"]
            self._usage(payload.get("usage"))
        elif kind == "message_stop":
            self.finished = True
        elif kind == "error":
            error = payload.get("error") if isinstance(payload.get("error"), dict) else {}
            raise StreamError(str(error.get("type") or "api_error"), str(error.get("message") or "stream error"))

    def _usage(self, value: Any) -> None:
        """Merge a ``usage`` object (``message_delta`` carries the running totals, so later values win)."""
        if isinstance(value, dict):
            self.usage.update({k: v for k, v in value.items() if isinstance(k, str)})

    def _delta(self, index: Any, delta: Any) -> None:
        block = self.blocks.get(index) if isinstance(index, int) else None
        if block is None or not isinstance(delta, dict):
            return
        kind = delta.get("type")
        if kind == "text_delta":
            text = delta.get("text") or ""
            block["text"] = block.get("text", "") + text
            if text and self._on_text is not None:
                self.streamed = True
                self._on_text(text)
        elif kind == "thinking_delta":
            text = delta.get("thinking") or ""
            block["thinking"] = block.get("thinking", "") + text
            if text and self._on_thinking is not None:
                self.streamed = True
                self._on_thinking(text)
        elif kind == "signature_delta":
            block["signature"] = block.get("signature", "") + (delta.get("signature") or "")
        elif kind == "input_json_delta":
            self._json.setdefault(index, []).append(delta.get("partial_json") or "")
        elif kind == "citations_delta" and isinstance(delta.get("citation"), dict):
            block.setdefault("citations", []).append(delta["citation"])

    def result(self) -> AssistantMessage:
        """The finished message. Text blocks that came out empty are dropped (the API refuses empty text in a
        request). A reply cut off at ``max_tokens`` loses its tool calls: they will not run, and a tool call left
        without a result would break the next request. Thinking blocks are kept exactly as received."""
        content: list[dict] = []
        bad: set[str] = set()
        for index in sorted(self.blocks):
            block = self.blocks[index]
            kind = block.get("type")
            if kind == "text" and not block.get("text"):
                continue
            if kind == "tool_use":
                if self.stop_reason == "max_tokens":
                    continue
                if index not in self._closed or block.get("_bad_input"):
                    bad.add(str(block.get("id")))
                    block = {k: v for k, v in block.items() if k != "_bad_input"}
            content.append(block)
        return AssistantMessage(content, self.stop_reason or "end_turn", dict(self.usage), bad)


# -- errors -------------------------------------------------------------------------------------------------

class Retryable(Exception):
    """Worth trying the round again: a network failure, a 5xx, ``overloaded_error``, a dropped stream."""


@dataclass
class RetryBudget:
    """The retries one prompt may still make, across all its rounds (``PROMPT_RETRIES``)."""

    left: int = PROMPT_RETRIES

    def take(self) -> bool:
        if self.left <= 0:
            return False
        self.left -= 1
        return True


class ThinkingRejected(AgentError):
    """A 400 because a thinking block's signature no longer binds to the conversation before it. The turn strips the
    thinking blocks and tries the round once more; if it still fails, this is shown like any other 400."""


class RateLimited(Exception):
    """A 429 worth waiting for (``Retry-After`` within ``MAX_RETRY_AFTER_S``)."""

    def __init__(self, retry_after: float, message: str):
        super().__init__(message)
        self.retry_after = retry_after
        self.message = message


def _envelope(body: bytes) -> dict:
    try:
        data = json.loads(body.decode("utf-8", "replace"))
    except ValueError:
        return {}
    error = data.get("error") if isinstance(data, dict) else None
    return error if isinstance(error, dict) else {}


def _link(value: Any, fallback: str) -> str:
    if isinstance(value, str) and value.strip():
        try:
            return config.browser_url(value, what="link").rstrip("/")
        except AuthError:
            pass
    return fallback


def _retry_after(headers: dict) -> float:
    try:
        return max(0.0, float(headers.get("retry-after", "")))
    except ValueError:
        return 5.0


def http_error(status: int, headers: dict, body: bytes, *, app_url: str) -> Exception:
    """The exception for a gateway answer that is not 200 (after the sign-in retry): ``Retryable``,
    ``RateLimited`` or an ``AgentError`` that says what to do."""
    error = _envelope(body)
    code = transport.error_code(error.get("code") or error.get("type") or "")
    server_text = transport.safe_text(error.get("message"), limit=300)
    if status == 402 or code == "insufficient_credits":
        billing = _link(error.get("action_url"), f"{app_url}/billing")
        details = error.get("details") if isinstance(error.get("details"), dict) else {}
        available = details.get("available_credits")
        if isinstance(available, (int, float)) and available > 0:
            return AgentError(402, f"This chat needs more OriginShape credits than you have left ({available:g}). "
                                   f"Start a new chat, or add credits at {billing}")
        return AgentError(402, f"You're out of OriginShape credits. Add more at {billing}")
    if status == 403:
        if code == "waitlisted":
            waitlist = _link(error.get("action_url"), f"{app_url}/waitlist")
            return AgentError(403, "Your OriginShape account is waiting for approval. You'll get an email when it's "
                                   f"approved: {waitlist}")
        if code == "suspended":
            return AgentError(403, server_text or transport.SUSPENDED_MESSAGE)
        return AgentError(403, f"OriginShape refused this request: {server_text or 'not allowed'}")
    if status == 429:
        if "usage limit" in server_text.lower() or _retry_after(headers) > MAX_RETRY_AFTER_S:
            return AgentError(429, server_text or "You've reached today's usage limit. Try again later.")
        return RateLimited(_retry_after(headers), server_text or "Too many requests at once.")
    if status == 501 or code == transport.LLM_NOT_CONFIGURED:
        return AgentError(501, transport.LLM_NOT_CONFIGURED_MESSAGE)
    if status == 413 or code == "request_too_large":
        return AgentError(413, "This chat has grown too large for the model service. Start a new chat.")
    if transport.is_unavailable(status):
        return Retryable(f"HTTP {status}")
    if status == 401:
        return SignInRequired(SIGNED_OUT_MESSAGE)
    refused = f"The model service refused the request (HTTP {status}): {server_text or code or 'no reason given'}"
    raw = str(error.get("message") or "").lower().replace("`", "")
    if status == 400 and any(phrase in raw for phrase in _SIGNATURE_PHRASES):
        return ThinkingRejected(400, refused)
    return AgentError(400 if 400 <= status < 500 else 502, refused)


# -- one exchange -------------------------------------------------------------------------------------------

def _shut(response: requests.Response | None) -> None:
    """Abort a response from another thread: shutting the socket wakes a blocked read at once (closing alone may
    not). Best effort; never raises."""
    if response is None:
        return
    try:
        raw = response.raw
        conn = getattr(raw, "_connection", None) or getattr(raw, "connection", None)
        sock = getattr(conn, "sock", None)
        if sock is None:
            fp = getattr(getattr(raw, "_fp", None), "fp", None)
            sock = getattr(getattr(fp, "raw", None), "_sock", None)
        if sock is not None:
            sock.shutdown(socket.SHUT_RDWR)
    except Exception:  # noqa: BLE001
        pass
    try:
        response.close()
    except Exception:  # noqa: BLE001
        pass


def _shut_later(response: requests.Response | None) -> None:
    """Close a response off the asyncio loop: urllib3's close can wait behind a concurrent socket read on Windows."""
    if response is not None:
        threading.Thread(target=_shut, args=(response,), name="oscar-gateway-close", daemon=True).start()


def _chunks(response: requests.Response):
    """The body as it arrives. ``read1`` returns whatever one socket read brings (chunked or not), so a delta is
    shown as soon as it is written; older urllib3 falls back to ``iter_content``."""
    raw = response.raw
    if hasattr(raw, "read1"):
        while True:
            data = raw.read1(65536)
            if not data:
                return
            yield data
    else:   # pragma: no cover - urllib3 1.x
        yield from response.iter_content(chunk_size=None)


def _read_capped(response: requests.Response) -> bytes:
    data = b""
    for chunk in _chunks(response):
        data += chunk
        if len(data) > MAX_ERROR_BODY:
            break
    return data[:MAX_ERROR_BODY]


def exchange(auth: AuthSession, url: str, body: bytes, headers: dict, builder: MessageBuilder,
             abort: threading.Event, holder: dict) -> AssistantMessage:
    """One blocking request and its stream (on a worker thread). Raises ``Retryable``, ``RateLimited``,
    ``AgentError``, ``StreamError`` or ``SignedOut``."""

    def send(auth_headers: dict[str, str]) -> tuple[Reply, requests.Response | None]:
        failure = ""
        try:
            response = requests.post(url, data=body, headers={**headers, **auth_headers}, stream=True,
                                     timeout=(CONNECT_TIMEOUT_S, READ_TIMEOUT_S), allow_redirects=False)
        except requests.RequestException as e:   # its text may quote a header: only the type travels
            failure = type(e).__name__
        except (OSError, ValueError) as e:
            failure = type(e).__name__
        if failure:
            raise Retryable(f"network: {failure}")
        holder["response"] = response
        if abort.is_set():
            _shut(response)
            raise Retryable("aborted")
        reply_headers = {k.lower(): v for k, v in response.headers.items()}
        if response.status_code != 200:
            data = _read_capped(response)
            response.close()
            return Reply(response.status_code, reply_headers, data), None
        return Reply(200, reply_headers, b""), response

    reply, response = auth.with_bearer(send)
    if response is None:
        raise http_error(reply.status, reply.headers, reply.body, app_url=auth.api_url)
    parser = SseParser()
    received = 0
    try:
        for chunk in _chunks(response):
            received += len(chunk)
            if received > MAX_STREAM_BYTES:
                raise StreamError("invalid_stream", "the answer was too long")
            for event, data in parser.feed(chunk):
                builder.handle(event, data)
            if builder.finished:
                break
    except (requests.RequestException, OSError, ValueError) as e:
        if abort.is_set():
            raise Retryable("aborted") from None
        raise Retryable(f"stream: {type(e).__name__}") from None
    finally:
        response.close()
    if not builder.finished:
        raise Retryable("the stream ended early")
    return builder.result()


# -- one round, with retries ----------------------------------------------------------------------------------

Callback = Callable[[str], Awaitable[None]]


async def _attempt(auth: AuthSession, url: str, body: bytes, headers: dict, on_text: Callback,
                   on_thinking: Callback) -> tuple[AssistantMessage | None, Exception | None, bool]:
    """One exchange on a daemon thread, its deltas forwarded in order. ``(message, error, streamed)``."""
    loop = asyncio.get_running_loop()
    events: asyncio.Queue = asyncio.Queue()
    abort = threading.Event()
    holder: dict = {}

    def post(kind: str, value: Any) -> None:
        try:
            loop.call_soon_threadsafe(events.put_nowait, (kind, value))
        except RuntimeError:
            pass

    builder = MessageBuilder(lambda t: post("text", t), lambda t: post("thinking", t))

    def work() -> None:
        try:
            post("done", exchange(auth, url, body, headers, builder, abort, holder))
        except BaseException as e:  # noqa: BLE001 - every outcome goes back to the loop
            post("error", e)

    threading.Thread(target=work, name="oscar-gateway", daemon=True).start()
    try:
        while True:
            kind, value = await events.get()
            if kind == "text":
                await on_text(value)
            elif kind == "thinking":
                await on_thinking(value)
            elif kind == "done":
                return value, None, builder.streamed
            else:
                return None, value, builder.streamed
    finally:
        abort.set()
        _shut_later(holder.get("response"))


async def complete(auth: AuthSession, data: bytes, headers: dict, *, on_text: Callback, on_thinking: Callback,
                   sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
                   budget: RetryBudget | None = None) -> AssistantMessage:
    """One model round (``data``: ``encode_body(request_body(...))``) with the retry rules (module docstring);
    ``budget`` is the prompt's (a fresh one when None). Raises ``AgentError`` (``ThinkingRejected`` among them) or
    ``SignInRequired``."""
    url = auth.api_url + GATEWAY_PATH
    budget = budget if budget is not None else RetryBudget(PROMPT_RETRIES)
    failures = rate_limits = 0
    while True:
        message, error, streamed = await _attempt(auth, url, data, headers, on_text, on_thinking)
        if error is None:
            return message
        if isinstance(error, StreamError):
            if error.error_type in ("overloaded_error", "api_error"):
                error = Retryable(error.error_type)
            else:
                raise AgentError(502, f"The model service stopped: {transport.safe_text(error.message, limit=300)}")
        if isinstance(error, SignedOut):
            if error.code == "suspended":
                raise AgentError(403, transport.SUSPENDED_MESSAGE)
            raise SignInRequired(SIGNED_OUT_MESSAGE)
        if isinstance(error, AuthUnavailable):   # the token could not be renewed: the server is unreachable
            error = Retryable("refresh unavailable")
        if isinstance(error, AuthError):
            raise AgentError(502, f"OriginShape did not accept the request: {error}")
        if isinstance(error, RateLimited):
            rate_limits += 1
            if rate_limits > MAX_RATE_RETRIES or not budget.take():
                raise AgentError(429, f"OriginShape is busy: {error.message} Try again in a moment.")
            logs.log_event("gateway", event="rate_limited", wait=error.retry_after)
            await sleep(min(error.retry_after, MAX_RETRY_AFTER_S))
            continue
        if isinstance(error, Retryable):
            failures += 1
            logs.log_event("gateway", level="warning", event="retry", reason=str(error), attempt=failures,
                           streamed=streamed)
            if failures > MAX_RETRIES or not budget.take():
                raise AgentError(502, UNREACHABLE_MESSAGE)
            if streamed:
                await on_text(DROPPED_NOTE)
            await sleep(BACKOFF_S[min(failures - 1, len(BACKOFF_S) - 1)])
            continue
        if isinstance(error, AgentError):
            raise error
        logs.log_event("gateway", level="error", event="unexpected", error=type(error).__name__)
        raise AgentError(502, UNREACHABLE_MESSAGE)
