"""Newline-delimited JSON-RPC 2.0 over a pair of byte streams, with asyncio.

One ``Connection`` class serves both directions this program speaks: ACP with SolidCraft on our own stdin/stdout,
and MCP with each tool server SolidCraft hands us (a child process's stdin/stdout). Both are one JSON object per
line, both sides send requests and notifications, and requests are answered out of order.

* Incoming requests run concurrently, one task each: a ``session/prompt`` that takes minutes never blocks a
  ``session/cancel`` or another session's ``session/new``. An unknown method is answered -32601.
* There is exactly one writer per connection, so lines never interleave. On stdout it is a dedicated thread: a
  client that stops reading can block it, but never the event loop.
* Stdin is read on a daemon thread too: it works the same for pipes, files and terminals on every OS, and a read
  that never returns cannot keep the process alive at exit.
* A line that is not JSON is ignored (logged); a reply to an unknown id is dropped.
* Limits against a hostile or broken peer: a line is at most ``MAX_LINE_BYTES`` (the rest of a longer one is skipped
  on our stdin; a tool server's connection ends), a message nests at most ``MAX_DEPTH`` levels (deeper ones are
  refused with -32600 before anything else reads them, so no later ``json.dumps`` or copy can hit Python's recursion
  limit), and an id must be a string or an integer.
* ``stdio_transport()`` moves the protocol stream off file descriptors 0 and 1 and points those at the null device:
  only this module's writer thread can write a line to SolidCraft, and no child process (a tool server, the browser,
  the keychain tool) can inherit our stdin or stdout, read SolidCraft's requests or corrupt the replies.
"""

from __future__ import annotations

import asyncio
import itertools
import json
import os
import queue
import sys
import threading
from collections.abc import Awaitable, Callable
from typing import Any

from . import logs
from .errors import INTERNAL_ERROR, METHOD_NOT_FOUND, AgentError, safe_message

MAX_LINE_BYTES = 64 * 1024 * 1024   # a screenshot is a few MB of base64; anything far beyond is refused
MAX_DEPTH = 64                      # ACP and SolidCraft's tool schemas nest under 15 levels
MAX_QUEUED_LINES = 32               # lines read from stdin but not yet dispatched (a client cannot flood our memory)
INVALID_REQUEST = -32600

RequestHandler = Callable[[str, Any], Awaitable[Any]]
NotificationHandler = Callable[[str, Any], Awaitable[None]]


class RemoteError(Exception):
    """The other side answered a request with a JSON-RPC error."""

    def __init__(self, code: int, message: str, data: Any = None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.data = data


class ConnectionClosed(Exception):
    """The stream ended (or was closed) before the answer came."""


def depth_ok(value: Any, limit: int = MAX_DEPTH) -> bool:
    """True when ``value`` (decoded JSON) nests at most ``limit`` objects and arrays deep. Iterative: it cannot itself
    run out of stack."""
    stack = [(value, 1)]
    while stack:
        item, depth = stack.pop()
        if isinstance(item, dict):
            children = item.values()
        elif isinstance(item, list):
            children = item
        else:
            continue
        if depth > limit:
            return False
        stack.extend((child, depth + 1) for child in children if isinstance(child, (dict, list)))
    return True


def _valid_id(value: Any) -> bool:
    return isinstance(value, str) or (isinstance(value, int) and not isinstance(value, bool))


# -- transports -------------------------------------------------------------------------------------------

class StdioTransport:
    """Our own stdin/stdout. stdout must carry nothing but JSON-RPC lines, so only this class writes to it."""

    def __init__(self, stdin=None, stdout=None):
        self._stdin = stdin if stdin is not None else sys.stdin.buffer
        self._stdout = stdout if stdout is not None else sys.stdout.buffer
        self._lines: asyncio.Queue[bytes | None] | None = None
        self._room = threading.BoundedSemaphore(MAX_QUEUED_LINES)   # the reader waits when the loop falls behind
        self._out: queue.Queue[bytes | None] = queue.Queue()
        self._writer = threading.Thread(target=self._write_loop, name="oscar-stdout", daemon=True)
        self._writer.start()

    def _read_loop(self, loop: asyncio.AbstractEventLoop) -> None:
        lines = self._lines
        try:
            while True:
                line = self._stdin.readline(MAX_LINE_BYTES + 1)
                if not line:
                    break
                if len(line) > MAX_LINE_BYTES and not line.endswith(b"\n"):
                    while True:   # skip the rest of an oversized line
                        rest = self._stdin.readline(MAX_LINE_BYTES)
                        if not rest or rest.endswith(b"\n"):
                            break
                    logs.log_event("rpc", level="warning", event="line_too_long")
                    continue
                self._room.acquire()
                loop.call_soon_threadsafe(lines.put_nowait, line)
        except (OSError, ValueError):
            pass
        finally:
            try:
                loop.call_soon_threadsafe(lines.put_nowait, None)
            except RuntimeError:   # the loop is already closed: nobody is reading
                pass

    async def read_line(self) -> bytes | None:
        if self._lines is None:
            self._lines = asyncio.Queue()
            threading.Thread(target=self._read_loop, args=(asyncio.get_running_loop(),), name="oscar-stdin",
                             daemon=True).start()
        line = await self._lines.get()
        if line is not None:
            self._room.release()
        return line

    def _write_loop(self) -> None:
        while True:
            data = self._out.get()
            try:
                if data is None:
                    return
                self._stdout.write(data)
                self._stdout.flush()
            except (OSError, ValueError):
                pass   # the client went away: nothing to tell it any more
            finally:
                self._out.task_done()

    async def write_line(self, data: bytes) -> None:
        self._out.put(data)

    def flush(self, timeout: float = 0.5) -> None:
        """Wait (a little) for queued lines to reach stdout: called on the way out."""
        done = threading.Event()

        def wait() -> None:
            self._out.join()
            done.set()

        threading.Thread(target=wait, daemon=True).start()
        done.wait(timeout)

    async def close(self) -> None:
        self._out.put(None)


class StreamTransport:
    """An asyncio stream pair: a child process's stdout (we read) and stdin (we write)."""

    def __init__(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter):
        self._reader = reader
        self._writer = writer

    async def read_line(self) -> bytes | None:
        try:
            line = await self._reader.readline()
        except (ValueError, asyncio.LimitOverrunError, ConnectionError):
            return None
        return line or None

    async def write_line(self, data: bytes) -> None:
        if self._writer.is_closing():
            raise ConnectionClosed("the stream is closed")
        self._writer.write(data)
        try:
            await self._writer.drain()
        except (ConnectionError, RuntimeError) as e:
            raise ConnectionClosed("the stream is closed") from e

    async def close(self) -> None:
        try:
            self._writer.close()
        except (OSError, RuntimeError):
            pass


# -- the connection ---------------------------------------------------------------------------------------

class Connection:
    """JSON-RPC peer over a transport. Call ``serve()`` (it returns at end of stream), then use ``request`` and
    ``notify`` from any task."""

    def __init__(self, transport, *, name: str, on_request: RequestHandler | None = None,
                 on_notification: NotificationHandler | None = None):
        self.name = name
        self._transport = transport
        self._on_request = on_request
        self._on_notification = on_notification
        self._ids = itertools.count(1)
        self._pending: dict[Any, asyncio.Future] = {}
        self._tasks: set[asyncio.Task] = set()
        self._write_lock = asyncio.Lock()
        self.closed = asyncio.Event()

    async def serve(self) -> None:
        try:
            while True:
                line = await self._transport.read_line()
                if line is None:
                    break
                line = line.strip()
                if line:
                    self._dispatch(line)
        finally:
            self._close_pending()
            self.closed.set()

    def _close_pending(self) -> None:
        pending, self._pending = self._pending, {}
        for future in pending.values():
            if not future.done():
                future.set_exception(ConnectionClosed(f"{self.name} closed the connection"))

    def _dispatch(self, line: bytes) -> None:
        try:
            message = json.loads(line.decode("utf-8"))
        except (ValueError, RecursionError):   # json.loads gives up past ~1000 levels with RecursionError
            logs.log_event("rpc", level="warning", event="not_json", peer=self.name, size=len(line))
            return
        if not isinstance(message, dict):
            logs.log_event("rpc", level="warning", event="not_an_object", peer=self.name)
            return
        method = message.get("method")
        request_id = message.get("id")
        if not depth_ok(message):
            logs.log_event("rpc", level="warning", event="too_deep", peer=self.name, size=len(line))
            self._refuse(request_id, isinstance(method, str) and request_id is not None)
            return
        if isinstance(method, str):
            if "id" in message and request_id is not None:
                if not _valid_id(request_id):
                    self._refuse(None, True)
                    return
                self._spawn(self._answer(request_id, method, message.get("params")))
            elif self._on_notification is not None:
                self._spawn(self._notified(method, message.get("params")))
            return
        if not _valid_id(request_id):
            return
        future = self._pending.pop(request_id, None)
        if future is None or future.done():
            return
        error = message.get("error")
        if isinstance(error, dict):
            future.set_exception(RemoteError(error.get("code", INTERNAL_ERROR) if isinstance(error.get("code"), int)
                                             else INTERNAL_ERROR, str(error.get("message") or ""), error.get("data")))
        else:
            future.set_result(message.get("result"))

    def _refuse(self, request_id: Any, is_request: bool) -> None:
        """A message we will not read: a request gets -32600 (with its id when that is usable), a reply fails the
        call it answers, anything else is dropped."""
        usable = _valid_id(request_id)
        if is_request:
            reply = {"jsonrpc": "2.0", "id": request_id if usable else None,
                     "error": {"code": INVALID_REQUEST, "message": "Invalid request."}}
            self._spawn(self._send_quietly(reply))
        elif usable:
            future = self._pending.pop(request_id, None)
            if future is not None and not future.done():
                future.set_exception(RemoteError(INVALID_REQUEST, "The answer was nested too deeply to read."))

    async def _send_quietly(self, message: dict) -> None:
        try:
            await self._send(message)
        except ConnectionClosed:
            pass

    def _spawn(self, coroutine) -> None:
        task = asyncio.get_running_loop().create_task(coroutine)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def _answer(self, request_id: Any, method: str, params: Any) -> None:
        try:
            if self._on_request is None:
                raise AgentError(METHOD_NOT_FOUND, f"Method not found: {method}")
            result = await self._on_request(method, params)
            reply = {"jsonrpc": "2.0", "id": request_id, "result": result if result is not None else {}}
        except AgentError as e:
            reply = {"jsonrpc": "2.0", "id": request_id, "error": e.to_dict()}
        except asyncio.CancelledError:
            return
        except Exception as e:  # noqa: BLE001 - a handler bug must still answer, and never with a traceback
            logs.log_event("rpc", level="error", event="handler_failed", peer=self.name, method=method,
                           error=type(e).__name__)
            reply = {"jsonrpc": "2.0", "id": request_id,
                     "error": {"code": INTERNAL_ERROR, "message": safe_message(f"Oscar hit an internal error "
                                                                               f"({type(e).__name__}).")}}
        try:
            await self._send(reply)
        except ConnectionClosed:
            pass

    async def _notified(self, method: str, params: Any) -> None:
        try:
            await self._on_notification(method, params)
        except asyncio.CancelledError:
            return
        except Exception as e:  # noqa: BLE001
            logs.log_event("rpc", level="error", event="notification_failed", peer=self.name, method=method,
                           error=type(e).__name__)

    async def _send(self, message: dict) -> None:
        data = (json.dumps(message, ensure_ascii=False, separators=(",", ":")) + "\n").encode("utf-8")
        async with self._write_lock:
            await self._transport.write_line(data)

    async def request(self, method: str, params: Any = None, *, timeout: float | None = None,
                      on_sent: Callable[[int], None] | None = None) -> Any:
        """Send a request and wait for its result. Raises ``RemoteError``, ``ConnectionClosed`` or
        ``asyncio.TimeoutError``. Cancelling the caller drops the wait; ``on_sent`` receives the request id, so a
        caller can tell the peer what it gave up on (MCP ``notifications/cancelled``)."""
        if self.closed.is_set():
            raise ConnectionClosed(f"{self.name} is closed")
        request_id = next(self._ids)
        future = asyncio.get_running_loop().create_future()
        self._pending[request_id] = future
        message = {"jsonrpc": "2.0", "id": request_id, "method": method}
        if params is not None:
            message["params"] = params
        try:
            await self._send(message)
            if on_sent is not None:
                on_sent(request_id)
            if timeout is None:
                return await future
            return await asyncio.wait_for(future, timeout)
        finally:
            self._pending.pop(request_id, None)

    async def notify(self, method: str, params: Any = None) -> None:
        message: dict = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            message["params"] = params
        await self._send(message)

    async def close(self) -> None:
        for task in list(self._tasks):
            task.cancel()
        self._close_pending()
        await self._transport.close()


def stdio_transport() -> StdioTransport:
    """The protocol stream on private copies of our stdin and stdout; fds 0 and 1 then point at the null device (see
    the module docstring). Binary, with every write through one thread."""
    if os.name == "nt":   # pragma: no cover - Windows: no newline translation on the protocol stream
        import msvcrt

        msvcrt.setmode(sys.stdin.fileno(), os.O_BINARY)
        msvcrt.setmode(sys.stdout.fileno(), os.O_BINARY)
    try:
        sys.stdout.flush()
    except (OSError, ValueError):
        pass
    stdin_fd, stdout_fd = os.dup(0), os.dup(1)   # dup() copies are not inherited by children (PEP 446)
    _park_std_fds()
    return StdioTransport(os.fdopen(stdin_fd, "rb"), os.fdopen(stdout_fd, "wb"))


def _park_std_fds() -> None:
    """Point fds 0 and 1 at the null device: a child that inherits them, or a stray ``print``, reads nothing and
    writes nowhere. On Windows ``dup2`` updates the process's standard handles too."""
    try:
        null = os.open(os.devnull, os.O_RDWR)
    except OSError:
        return
    try:
        os.dup2(null, 0)
        os.dup2(null, 1)
    except OSError:
        pass
    finally:
        os.close(null)
