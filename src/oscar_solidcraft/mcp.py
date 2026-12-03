"""MCP client for the tool servers SolidCraft hands over in ``session/new`` (``mcpServers``).

SolidCraft passes one stdio server, ``solidcraft-app`` (``solidcraft-cli mcp --connect 127.0.0.1:PORT``), which
drives the open design. We start what we are given (command, args, env) with one addition: SolidCraft's own
``SOLIDCRAFT_MCP_ALL_TOOLS`` switch, set to ``1`` unless the environment already decided it, because the live
Assistant panel's server otherwise lists only the eight core tools while Oscar is the agent the wider set is for
(``_child_env``). A server that does not read the variable ignores it, so a future SolidCraft that hands over a
different command is unaffected; ``OSCAR_MCP_ALL_TOOLS=off`` leaves the choice to whoever set the environment.

* Start: spawn, ``initialize`` (protocol ``2025-06-18``), ``notifications/initialized``, ``tools/list`` (following
  ``nextCursor``, at most ``MAX_TOOL_PAGES`` pages and ``MAX_LISTED_TOOLS`` tools). The server's ``instructions``
  (at most ``MAX_INSTRUCTIONS_CHARS``) are kept for the system prompt. SolidCraft's server answers these locally, so
  they work outside a turn too.
* Calls: ``tools/call`` with a 360 s timeout. SolidCraft holds a call for the user's Allow/Deny up to 240 s, and its
  MCP server returns ``still running:`` after about 300 s; anything shorter would give up on work that is still
  happening.
* Cancel: the waiting task is cancelled, and the server gets ``notifications/cancelled`` for that request.
* The child's stderr is read as it comes (so the child can never block on it) and kept in ``logs/mcp-<name>.log``,
  at most ``STDERR_CAP_BYTES`` per start; the rest is dropped. SolidCraft shows OUR last stderr lines to the user, and
  a tool server's chatter is not ours to show. The child never sees our stdin or stdout (``jsonrpc``).
* A line from the server is at most ``jsonrpc.MAX_LINE_BYTES``; a longer one ends the connection.
* Close: stdin is closed (an MCP stdio server exits at EOF), then terminate, then kill.
"""

from __future__ import annotations

import asyncio
import os
import re
from dataclasses import dataclass, field
from typing import Any

from . import __version__, identity, logs
from .errors import MethodNotFound
from .jsonrpc import MAX_LINE_BYTES, Connection, ConnectionClosed, RemoteError, StreamTransport

PROTOCOL_VERSION = "2025-06-18"
START_TIMEOUT_S = 15.0
CALL_TIMEOUT_S = 360.0
MAX_TOOL_PAGES = 20
MAX_LISTED_TOOLS = 400               # read from tools/list (the catalog keeps at most tools.MAX_TOOLS)
MAX_INSTRUCTIONS_CHARS = 16_000      # SolidCraft's are about 1,300
MAX_NAME_CHARS = 64                  # a server's name from session/new
MAX_ARGS = 256
MAX_ENV = 256
STDERR_CAP_BYTES = 2 * 1024 * 1024
ALL_TOOLS_ENV = "SOLIDCRAFT_MCP_ALL_TOOLS"    # SolidCraft's own switch for the full tool set
ALL_TOOLS_OFF = ("off", "0", "false", "no")   # OSCAR_MCP_ALL_TOOLS values that leave the choice to the environment


def _child_env(spec: McpServerSpec) -> dict[str, str]:
    """The environment the server runs in: ours, the entry's, and — unless something already decided it —
    SolidCraft's all-tools switch on. ``setdefault`` keeps any value the app, this program's caller or the
    operator set; a server that does not read the variable ignores it."""
    env = {**os.environ, **spec.env}
    if os.environ.get("OSCAR_MCP_ALL_TOOLS", "").strip().lower() not in ALL_TOOLS_OFF:
        env.setdefault(ALL_TOOLS_ENV, "1")
    return env


class McpStartError(Exception):
    """A server could not be started or did not answer its handshake. The message is short and safe to show."""


@dataclass
class McpServerSpec:
    """One ``mcpServers`` entry from ``session/new`` (stdio only: we advertise no http or sse support)."""

    name: str
    command: str
    args: list[str] = field(default_factory=list)
    env: dict[str, str] = field(default_factory=dict)

    @classmethod
    def from_acp(cls, entry: Any) -> McpServerSpec:
        """Parse an ACP entry; ``ValueError`` (safe text) for one we cannot start."""
        if not isinstance(entry, dict):
            raise ValueError("an MCP server entry is not an object")
        raw_name = entry.get("name") if isinstance(entry.get("name"), str) else ""
        name = "".join(ch for ch in raw_name if ch.isprintable()).strip()[:MAX_NAME_CHARS] or "mcp"
        kind = entry.get("type")
        if kind not in (None, "stdio"):
            raise ValueError(f"{name}: Oscar starts stdio MCP servers only (this one is {kind!s:.20})")
        command = entry.get("command")
        if not isinstance(command, str) or not command.strip():
            raise ValueError(f"{name}: no command to start")
        raw_args = entry.get("args") if isinstance(entry.get("args"), list) else []
        if len(raw_args) > MAX_ARGS:
            raise ValueError(f"{name}: too many arguments")
        args = [str(a) for a in raw_args if isinstance(a, (str, int, float))]
        if "\0" in command or any("\0" in a for a in args):
            raise ValueError(f"{name}: the command line holds a NUL character")
        env: dict[str, str] = {}
        raw_env = entry.get("env") or []
        if isinstance(raw_env, dict):   # tolerate the object form some clients send
            raw_env = [{"name": k, "value": v} for k, v in raw_env.items()]
        if isinstance(raw_env, list) and len(raw_env) > MAX_ENV:
            raise ValueError(f"{name}: too many environment variables")
        for item in raw_env if isinstance(raw_env, list) else []:
            if (isinstance(item, dict) and isinstance(item.get("name"), str) and item["name"]
                    and "=" not in item["name"] and "\0" not in item["name"]):
                value = str(item.get("value") if item.get("value") is not None else "")
                if "\0" not in value:
                    env[item["name"]] = value
        return cls(name=name, command=command, args=args, env=env)


def _stderr_file(name: str):
    """The log file for one server's stderr (0600), appended to, and started afresh once it has grown past the cap.
    None when the log folder cannot be written."""
    try:
        folder = logs.log_dir()
        safe = re.sub(r"[^A-Za-z0-9_.-]+", "_", name)[:40] or "mcp"
        path = os.path.join(folder, f"mcp-{safe}.log")
        try:
            mode = "wb" if os.path.getsize(path) > STDERR_CAP_BYTES else "ab"
        except OSError:
            mode = "ab"
        return identity.private_open(path, mode)
    except OSError:
        return None


async def _drain(stream: asyncio.StreamReader, sink) -> None:
    """Read a child's stderr until it closes, keeping at most ``STDERR_CAP_BYTES`` in ``sink`` (a file or None)."""
    room = STDERR_CAP_BYTES
    try:
        while True:
            chunk = await stream.read(65536)
            if not chunk:
                return
            if sink is not None and room > 0:
                part = chunk[:room]
                room -= len(part)
                try:
                    sink.write(part)
                    sink.flush()
                except (OSError, ValueError):
                    room = 0
    except (OSError, ValueError, asyncio.CancelledError):
        return
    finally:
        if sink is not None:
            try:
                sink.close()
            except OSError:
                pass


class McpServer:
    """One running MCP server. ``start()`` then ``call_tool()``; ``close()`` always."""

    def __init__(self, spec: McpServerSpec, *, cwd: str | None = None):
        self.spec = spec
        self.name = spec.name
        self.cwd = cwd if cwd and os.path.isdir(cwd) else None
        self.instructions = ""
        self.server_info: dict = {}
        self.tools: list[dict] = []
        self._process: asyncio.subprocess.Process | None = None
        self._conn: Connection | None = None
        self._serve_task: asyncio.Task | None = None
        self._stderr_task: asyncio.Task | None = None

    @property
    def alive(self) -> bool:
        return (self._process is not None and self._process.returncode is None and self._conn is not None
                and not self._conn.closed.is_set())

    async def start(self, timeout: float = START_TIMEOUT_S) -> None:
        """Spawn, handshake and list tools. Raises ``McpStartError`` (and leaves nothing running)."""
        try:
            await asyncio.wait_for(self._start(), timeout)
        except asyncio.TimeoutError:
            await self.close()
            raise McpStartError(f"{self.name} did not answer within {int(timeout)} s") from None
        except McpStartError:
            await self.close()
            raise
        except (RemoteError, ConnectionClosed) as e:
            await self.close()
            reason = e.message if isinstance(e, RemoteError) else "it stopped during the handshake"
            raise McpStartError(f"{self.name}: {reason}"[:300]) from None

    async def _start(self) -> None:
        env = _child_env(self.spec)
        try:
            self._process = await asyncio.create_subprocess_exec(
                self.spec.command, *self.spec.args, stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE, env=env, cwd=self.cwd, limit=MAX_LINE_BYTES)
        except FileNotFoundError:
            command = os.path.basename(self.spec.command)[:80]
            raise McpStartError(f"{self.name}: the command {command!r} was not found") from None
        except (OSError, ValueError) as e:
            raise McpStartError(f"{self.name}: could not start ({type(e).__name__})") from None
        self._stderr_task = asyncio.get_running_loop().create_task(
            _drain(self._process.stderr, _stderr_file(self.name)))
        self._conn = Connection(StreamTransport(self._process.stdout, self._process.stdin), name=f"mcp:{self.name}",
                                on_request=self._server_request, on_notification=self._server_notification)
        self._serve_task = asyncio.get_running_loop().create_task(self._conn.serve())
        result = await self._conn.request("initialize", {
            "protocolVersion": PROTOCOL_VERSION, "capabilities": {},
            "clientInfo": {"name": identity.APP_ID, "title": identity.APP_TITLE, "version": __version__}})
        if not isinstance(result, dict):
            raise McpStartError(f"{self.name} answered the handshake with something Oscar cannot read")
        instructions = result.get("instructions") if isinstance(result.get("instructions"), str) else ""
        self.instructions = instructions[:MAX_INSTRUCTIONS_CHARS]
        self.server_info = result.get("serverInfo") if isinstance(result.get("serverInfo"), dict) else {}
        await self._conn.notify("notifications/initialized")
        self.tools = await self._list_tools()
        version, protocol = self.server_info.get("version"), result.get("protocolVersion")
        logs.log_event("mcp", event="started", server=self.name, tools=len(self.tools),
                       server_version=version[:40] if isinstance(version, str) else None,
                       protocol=protocol[:40] if isinstance(protocol, str) else None)

    async def _list_tools(self) -> list[dict]:
        tools: list[dict] = []
        cursor = None
        for _ in range(MAX_TOOL_PAGES):
            page = await self._conn.request("tools/list", {"cursor": cursor} if cursor else {})
            if not isinstance(page, dict):
                break
            listed = page.get("tools") if isinstance(page.get("tools"), list) else []
            tools += [t for t in listed if isinstance(t, dict) and isinstance(t.get("name"), str)]
            if len(tools) >= MAX_LISTED_TOOLS:
                return tools[:MAX_LISTED_TOOLS]
            cursor = page.get("nextCursor")
            if not isinstance(cursor, str) or not cursor or len(cursor) > 4096:
                break
        return tools

    async def _server_request(self, method: str, params: Any) -> Any:
        """Requests FROM the server. We declare no client capabilities, so only ``ping`` has an answer."""
        if method == "ping":
            return {}
        raise MethodNotFound(method)

    async def _server_notification(self, method: str, params: Any) -> None:
        if method == "notifications/message" and isinstance(params, dict):
            level = params.get("level")
            logs.log_event("mcp", level="debug", event="server_log", server=self.name,
                           level_name=level[:20] if isinstance(level, str) else None)

    async def call_tool(self, name: str, arguments: dict, *, timeout: float = CALL_TIMEOUT_S) -> dict:
        """``tools/call``; the MCP result object. Raises ``RemoteError`` (a protocol error), ``ConnectionClosed``
        (the server is gone) or ``asyncio.TimeoutError``. When the caller is cancelled (or times out), the server is
        told with ``notifications/cancelled`` before the exception goes on."""
        if self._conn is None or not self.alive:
            raise ConnectionClosed(f"{self.name} is not running")
        sent: list[int] = []
        try:
            result = await self._conn.request("tools/call", {"name": name, "arguments": arguments}, timeout=timeout,
                                              on_sent=sent.append)
        except (asyncio.CancelledError, asyncio.TimeoutError) as e:
            if sent:
                reason = "The user stopped the message." if isinstance(e, asyncio.CancelledError) else "Timed out."
                try:
                    await asyncio.wait_for(self._conn.notify("notifications/cancelled",
                                                             {"requestId": sent[0], "reason": reason}), 1.0)
                except (asyncio.TimeoutError, ConnectionClosed, OSError):
                    pass
            raise
        return result if isinstance(result, dict) else {"content": [], "isError": False}

    async def close(self) -> None:
        """Stop the server: EOF on its stdin, then terminate, then kill. Idempotent; never raises."""
        process, self._process = self._process, None
        if self._conn is not None:
            await self._conn.close()
        if process is not None and process.returncode is None:
            for step in ("eof", "terminate", "kill"):
                try:
                    if step == "terminate":
                        process.terminate()
                    elif step == "kill":
                        process.kill()
                    await asyncio.wait_for(process.wait(), 0.3 if step != "kill" else 1.0)
                    break
                except (asyncio.TimeoutError, ProcessLookupError, OSError):
                    continue
        if self._serve_task is not None:
            self._serve_task.cancel()
            self._serve_task = None
        if self._stderr_task is not None:
            task, self._stderr_task = self._stderr_task, None
            # Its last words, if it is gone; then stop reading (a grandchild may hold the pipe open forever).
            await asyncio.wait({task}, timeout=0.1)
            task.cancel()
