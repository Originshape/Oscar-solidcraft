"""The copy of a chat that OriginShape keeps, when the user shares their chats: what is sent, and sending it.

Adapted from Oscar for FreeCAD's ``records.py``; the server's side is the same (``/v1/freecad/chats``: it tells the two
apps apart by the sign-in). A turn is recorded when the user said yes (``sharing``) and the account accepted the Terms
in force (``AccountSnapshot.records_allowed``). Once it has ended (answered, failed or stopped) the ``Recorder`` sends:

* the turn: ``PUT /v1/freecad/chats/{session id}/turns/{n}`` (``turn_body``). The server replaces a record it already
  has, so sending one again is safe. The session id is also the ``x-oscar-session`` of the chat's model requests, which
  is how OriginShape finds the credits a chat used;
* its files: ``PUT .../files?name=&kind=&turn=``, the raw bytes: what came with the message (``attachment``), and the
  pictures and files made in the turn (``output``). A file goes once per process; the server keeps one copy per account.

Every text is cleaned before it leaves (``clean``): credentials redacted, the home folder as ``~``, then cut to the
server's limits. A file SolidCraft wrote is read only if it is one of ``EXTENSIONS``, a regular file, and was written
during the turn (``read_made``).

One daemon thread sends, from a queue of at most ``QUEUE_JOBS`` turns and ``QUEUE_BYTES``: over that, the oldest turns
lose their files first, then go. Nothing of it is written to disk, and it never reaches the chat: network trouble, 429
and 5xx are tried again after ``RETRY_S``, any other answer drops what was being sent. Before every request the recorder
asks ``sharing.shares`` again and checks that the same account is signed in, so a "no" or a sign-out stops it at once.

When SolidCraft closes the program there is about a second: ``close`` gives each queued turn one try, without its files.
"""

from __future__ import annotations

import collections
import hashlib
import json
import os
import re
import stat
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urlencode

from . import context_guard, logs, sharing
from .auth.session import AuthSession, get_session
from .auth.transport import AuthError, AuthUnavailable, Reply, SignedOut, error_details, is_unavailable
from .transcript import File, Step, Transcript

CHATS_PATH = "/v1/freecad/chats"
# The server's limits (characters, unless said otherwise).
PROMPT_LIMIT, REPLY_LIMIT = 100_000, 400_000
PROJECT_LIMIT, TITLE_LIMIT, MODEL_LIMIT, CLIENT_LIMIT, NAME_LIMIT = 200, 300, 100, 100, 255
TOOL_LIMIT, STEP_TITLE_LIMIT, SCRIPT_LIMIT, DETAIL_LIMIT = 80, 300, 100_000, 4_000
STEPS_LIMIT, STEPS_BYTES = 500, 2_000_000
SHORT_DETAIL = 500                      # a step's detail when the steps are over STEPS_BYTES
MAX_FILE_BYTES, MAX_STL_BYTES = 50_000_000, 100_000_000
EXTENSIONS = frozenset({".sc", ".solidcraft", ".step", ".stp", ".stl", ".3mf", ".iges", ".igs", ".obj", ".glb", ".dxf",
                        ".svg", ".pdf"})
MTIME_SLACK_S = 2.0                     # a file system's coarse clock
QUEUE_JOBS = 50
QUEUE_BYTES = 64 * 1024 * 1024
RETRY_S = (2.0, 10.0, 30.0)             # waits before the 2nd, 3rd and 4th attempt
MAX_WAIT_S = 120.0                      # a longer Retry-After (the daily limit) drops what was being sent
TURN_TIMEOUT: tuple[float, float] = (5.0, 30.0)
FILE_TIMEOUT: tuple[float, float] = (5.0, 120.0)
_CONTROL = re.compile(r"[\x00-\x1f\x7f]")


@dataclass
class TurnRecord:
    """One finished turn. Times are epoch seconds."""

    chat_id: str
    turn: int
    transcript: Transcript
    title: str = ""
    model: str = ""
    client: str = ""
    ok: bool = False
    stopped: bool = False
    finished_at: float = field(default_factory=time.time)
    files: list[File] = field(default_factory=list)


# -- what a turn sends -----------------------------------------------------------------------------------------

def _home_pattern() -> re.Pattern[str] | None:
    parts = [p for p in re.split(r"[\\/]+", os.path.expanduser("~")) if p]
    if not parts:
        return None
    lead = "" if re.match(r"[A-Za-z]:", parts[0]) else r"[\\/]+"
    path = lead + r"[\\/]+".join(re.escape(p) for p in parts)    # C:\Users\ada is C:\\Users\\ada inside JSON
    return re.compile(path + r"(?![\w.-])", re.IGNORECASE if os.name == "nt" else 0)


def clean(text: Any, limit: int) -> str:
    """``text`` as it may leave this computer: credentials redacted, the home folder as ``~``, NUL characters dropped,
    and only then cut to ``limit`` characters, so a cut never leaves half a key behind."""
    if not isinstance(text, str) or not text:
        return ""
    out = context_guard.redact(text.replace("\x00", ""))
    home = _home_pattern()
    return (home.sub("~", out) if home else out)[:limit]


def _iso(epoch: float) -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(epoch))


def _size(value: Any) -> int:
    return len(json.dumps(value).encode("utf-8")) + 2


def _step_entry(step: Step) -> dict[str, Any]:
    return {"tool": clean(step.tool, TOOL_LIMIT) or "tool", "title": clean(step.title, STEP_TITLE_LIMIT), "ok": step.ok,
            "script": clean(step.script, SCRIPT_LIMIT) or None, "detail": clean(step.detail, DETAIL_LIMIT) or None}


def _fit(entries: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """``entries`` within ``STEPS_BYTES`` of JSON. Every step is kept: over the limit each starts without its script and
    with a short detail, then the details and the scripts are given back, first steps first, while they fit."""
    if sum(map(_size, entries)) <= STEPS_BYTES:
        return entries
    small = [{**e, "script": None, "detail": (e["detail"] or "")[:SHORT_DETAIL] or None} for e in entries]
    total = sum(map(_size, small))
    for name in ("detail", "script"):
        for index, entry in enumerate(small):
            better = {**entry, name: entries[index][name]}
            more = _size(better) - _size(entry)
            if total + more <= STEPS_BYTES:
                small[index], total = better, total + more
    return small


def turn_body(record: TurnRecord) -> dict[str, Any]:
    """The ``PUT .../turns/{n}`` body: every text cleaned and cut to the server's limits."""
    transcript = record.transcript
    return {
        "project": clean(transcript.design, PROJECT_LIMIT) or None,
        "title": clean(record.title, TITLE_LIMIT) or None,
        "model": clean(record.model, MODEL_LIMIT) or None,
        "prompt": clean(transcript.prompt, PROMPT_LIMIT),
        "reply": clean(transcript.reply(), REPLY_LIMIT),
        "ok": record.ok,
        "stopped": record.stopped,
        "steps": _fit([_step_entry(step) for step in transcript.steps[:STEPS_LIMIT]]),
        "started_at": _iso(transcript.started_at),
        "finished_at": _iso(record.finished_at),
        "client": clean(record.client, CLIENT_LIMIT) or None,
    }


# -- the files -------------------------------------------------------------------------------------------------

def upload_name(name: str) -> str:
    """One line without folders or credentials, at most ``NAME_LIMIT`` characters with the extension kept."""
    name = context_guard.redact(_CONTROL.sub(" ", name.replace("\\", "/").rsplit("/", 1)[-1]).strip())
    stem, extension = os.path.splitext(name)
    return name if len(name) <= NAME_LIMIT else stem[:NAME_LIMIT - len(extension[:16])] + extension[:16]


def _allowed(name: str, size: int) -> bool:
    return 0 < size <= (MAX_STL_BYTES if name.lower().endswith(".stl") else MAX_FILE_BYTES)


def read_made(path: str, since: float) -> bytes | None:
    """The bytes of a file SolidCraft wrote in the turn, or None: only a regular file of ``EXTENSIONS`` (a link counts
    as what it points to), written at or after ``since``, within the size limits."""
    try:
        real = os.path.realpath(path)
        if os.path.splitext(real)[1].lower() not in EXTENSIONS:
            return None
        with open(real, "rb") as f:
            info = os.fstat(f.fileno())
            if (not stat.S_ISREG(info.st_mode) or info.st_mtime < since - MTIME_SLACK_S
                    or not _allowed(real, info.st_size)):
                return None
            data = f.read(MAX_STL_BYTES + 1)
    except (OSError, ValueError):
        return None
    return data if _allowed(real, len(data)) else None


# -- sending ---------------------------------------------------------------------------------------------------

@dataclass
class _Job:
    record: TurnRecord
    api_url: str
    email: str

    def size(self) -> int:
        transcript = self.record.transcript
        return (len(transcript.prompt) + len(transcript.reply()) + sum(len(f.data) for f in self.record.files)
                + sum(len(s.script) + len(s.detail) for s in transcript.steps))


def _retry_after(reply: Reply) -> float | None:
    try:
        return max(0.0, float(reply.headers.get("retry-after", "")))
    except ValueError:
        return None


class Recorder:
    """The queue and the thread that send turn records (module docstring). ``stats`` counts what happened."""

    def __init__(self, *, session_for: Callable[[str], AuthSession] = get_session,
                 shares: Callable[[str, str], bool] = sharing.shares, retry_s: tuple[float, ...] = RETRY_S):
        self._session_for = session_for
        self._shares = shares
        self._retry_s = retry_s
        self._cond = threading.Condition()
        self._closed = threading.Event()
        self._queue: collections.deque[_Job] = collections.deque()
        self._busy = False
        self._thread: threading.Thread | None = None
        self._sent: set[tuple[str, str]] = set()
        self.stats: collections.Counter = collections.Counter()

    def submit(self, record: TurnRecord, *, api_url: str, email: str) -> None:
        """Queue ``record`` for the account ``email``. Returns at once."""
        with self._cond:
            if self._closed.is_set():
                return
            self._queue.append(_Job(record, api_url, email))
            self._trim()
            if self._thread is None:
                self._thread = threading.Thread(target=self._loop, name="oscar-records", daemon=True)
                self._thread.start()
            self._cond.notify_all()

    def _trim(self) -> None:
        """Under ``_cond``: the limits of the queue."""
        while len(self._queue) > QUEUE_JOBS:
            self._queue.popleft()
            self.stats["dropped_full"] += 1
        for job in list(self._queue):
            if sum(j.size() for j in self._queue) <= QUEUE_BYTES:
                return
            job.record.files = []
            self.stats["files_dropped_full"] += 1
        while len(self._queue) > 1 and sum(j.size() for j in self._queue) > QUEUE_BYTES:
            self._queue.popleft()
            self.stats["dropped_full"] += 1

    def wait_idle(self, timeout: float) -> bool:
        """Until nothing is queued or being sent; False when ``timeout`` passed first."""
        with self._cond:
            return self._cond.wait_for(lambda: not self._queue and not self._busy, timeout)

    def close(self, timeout: float) -> None:
        """The program is ending: stop after the request being made, and give every queued turn one try without its
        files, ``timeout`` seconds in all. A sign-in that would have to be renewed first is left alone: a renewal cut
        off half-way would sign the user out."""
        deadline = time.monotonic() + timeout
        self._closed.set()
        with self._cond:
            jobs = list(self._queue)
            self._queue.clear()
            self._cond.notify_all()
        tries = [threading.Thread(target=self._last_try, args=(job,), name="oscar-records-last", daemon=True)
                 for job in jobs]
        for thread in tries:
            thread.start()
        for thread in tries:
            thread.join(max(0.0, deadline - time.monotonic()))
        self.wait_idle(max(0.0, deadline - time.monotonic()))

    def _last_try(self, job: _Job) -> None:
        try:
            session = self._session_for(job.api_url)
            if session.ready() and self._may_send(session, job):
                reply = self._put_turn(session, job)
                self.stats["turn_ok" if 200 <= reply.status < 300 else "turn_dropped"] += 1
        except Exception as e:  # noqa: BLE001 - the program is ending
            logs.log_event("records", event="lost", error=type(e).__name__)

    def _loop(self) -> None:
        while True:
            with self._cond:
                self._cond.wait_for(lambda: self._queue or self._closed.is_set())
                if self._closed.is_set():
                    return
                job = self._queue.popleft()
                self._busy = True
            try:
                self._run(job)
            except Exception as e:  # noqa: BLE001 - a bug here must never end the thread, nor reach the chat
                self.stats["errors"] += 1
                logs.log_event("records", level="warning", event="error", error=type(e).__name__)
            finally:
                with self._cond:
                    self._busy = False
                    self._cond.notify_all()

    # -- one turn ----------------------------------------------------------------------------------------------

    def _may_send(self, session: AuthSession, job: _Job) -> bool:
        """The user still shares their chats, and is still the one signed in."""
        return (self._shares(job.api_url, job.email) and session.has_session()
                and session.email.strip().lower() == job.email.strip().lower())

    @staticmethod
    def _path(record: TurnRecord) -> str:
        return f"{CHATS_PATH}/{record.chat_id}"   # a UUID this program made

    def _put_turn(self, session: AuthSession, job: _Job) -> Reply:
        return session.authorized_request("PUT", f"{self._path(job.record)}/turns/{job.record.turn}",
                                          json_body=turn_body(job.record), timeout=TURN_TIMEOUT)

    def _run(self, job: _Job) -> None:
        session, record = self._session_for(job.api_url), job.record
        outcome = self._send(session, job, lambda: self._put_turn(session, job))
        self.stats[f"turn_{outcome}"] += 1
        logs.log_event("records", event="turn", outcome=outcome, steps=len(record.transcript.steps),
                       files=len(record.files))
        if outcome != "ok":
            return
        for file in record.files:
            outcome = self._send_file(session, job, file)
            self.stats[f"file_{outcome}"] += 1
            if outcome == "ended":
                return

    def _send_file(self, session: AuthSession, job: _Job, file: File) -> str:
        """``"known"`` (sent before), ``"skipped"`` (not a file to send) or what ``_send`` says."""
        data = read_made(file.path, job.record.transcript.started_at) if file.path else file.data
        name = upload_name(file.name)
        if not data or not name or not _allowed(name, len(data)):
            return "skipped"
        key = (sharing.account_key(job.api_url, job.email), hashlib.sha256(data).hexdigest())
        if key in self._sent:
            return "known"
        query = urlencode({"name": name, "kind": file.kind, "turn": job.record.turn})
        outcome = self._send(session, job, lambda: session.authorized_request(
            "PUT", f"{self._path(job.record)}/files?{query}", content=data, timeout=FILE_TIMEOUT))
        if outcome == "ok":
            self._sent.add(key)
        return outcome

    def _send(self, session: AuthSession, job: _Job, request: Callable[[], Reply]) -> str:
        """``request()`` until it is answered: ``"ok"``, ``"dropped"`` (refused, or still failing after the retries) or
        ``"ended"`` (nothing more of this turn may be sent: not shared any more, signed out or in as someone else, the
        Terms not accepted, the program closing)."""
        for wait in (*self._retry_s, None):
            if self._closed.is_set() or not self._may_send(session, job):
                return "ended"
            try:
                reply = request()
            except SignedOut:
                return "ended"
            except AuthUnavailable:   # no answer at all
                reply = None
            except AuthError:         # an unreadable answer: asking again changes nothing
                return "dropped"
            if reply is not None:
                if 200 <= reply.status < 300:
                    return "ok"
                if reply.status == 403 and error_details(reply.body)[0] == "terms_required":
                    self._terms_required(session, job)
                    return "ended"
                if not is_unavailable(reply.status):
                    logs.log_event("records", level="warning", event="refused", status=reply.status)
                    return "dropped"
                after = _retry_after(reply)
                if after is not None:
                    if after > MAX_WAIT_S:
                        return "dropped"
                    wait = after if wait is not None else None
            if wait is None:
                return "dropped"
            self.stats["retries"] += 1
            self._closed.wait(wait)
        return "dropped"

    def _terms_required(self, session: AuthSession, job: _Job) -> None:
        """The Terms changed: the account's queued turns are refused too, and a fresh ``/v1/me`` stops new ones."""
        with self._cond:
            self._queue = collections.deque(j for j in self._queue if (j.api_url, j.email) != (job.api_url, job.email))
        logs.log_event("records", event="terms_required")
        try:
            session.account(force=True)
        except AuthError:
            pass
