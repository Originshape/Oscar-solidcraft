"""The Agent Client Protocol side: what SolidCraft's Assistant panel talks to on our stdin/stdout.

Hand-rolled on ``jsonrpc.Connection`` rather than the ``agent-client-protocol`` SDK, because SolidCraft 0.26 still
sends ``session/set_model`` and reads ``models`` from ``session/new``, both removed from the spec and missing from
the SDK. ``docs/architecture.md`` describes what SolidCraft sends and expects.

Methods: ``initialize``, ``authenticate``, ``logout``, ``session/new``, ``session/prompt``, ``session/set_model``,
``session/set_config_option``, ``session/set_mode``; the notification ``session/cancel``. Anything else is -32601.

Rules that shape this file:

* ``initialize`` never fails for sign-in reasons (SolidCraft would then show no sign-in method at all).
* SolidCraft's Test button gives ``initialize`` and ``session/new`` ONE 20 s deadline, so ``session/new`` decides
  quickly: a local check of the stored sign-in, a token renewal bounded by ``TOKEN_WAIT_S``, the model list bounded
  by ``MODELS_WAIT_S`` (with a built-in fallback).
* -32000 means "sign in" to SolidCraft, and so does any message with "auth" in it (``errors``).
* "New chat" reuses this process: many sessions, the oldest closed beyond ``MAX_SESSIONS``.
* ``session/prompt`` is always answered, ``cancelled`` included: SolidCraft stays busy until it is.
* ``/share on`` and ``/share off``, sent as a message, are answered here and never reach the model (``sharing``).
* EOF on stdin or SIGTERM: turns are cancelled, MCP servers stopped, and the process exits within a second
  (SolidCraft kills the whole process group 1.2 s after closing stdin).
* stderr stays quiet: SolidCraft shows its last lines to the user. A traceback (an uncaught exception in a thread or a
  task, a crash) or a Python warning goes to the log as its type only (``quiet_stderr``): tracebacks carry file paths,
  and an exception's text can carry a URL.
* What the client sends is bounded before it is used: its name and version (they reach a request header and the
  system prompt) are short printable text, ``session/new`` starts at most ``MAX_MCP_SERVERS`` tool servers, and its
  note for agents (``_meta.systemPrompt.append``, sent with every model request) is at most ``MAX_SYSTEM_APPEND``
  characters.
* While a chat is open the sign-in is used every ``HEARTBEAT_S`` (``/v1/me``), until the process ends: OriginShape's
  website shows SolidCraft as running only while it is used. The label is sent again only when it changed (credits,
  a sign-in revoked on the website). Signed out, nothing is asked.
"""

from __future__ import annotations

import asyncio
import collections
import os
import platform
import signal
import sys
import threading
import time
import uuid
import warnings
from dataclasses import dataclass, field
from typing import Any

from . import __version__, browser, identity, logs, sharing, status
from .auth import account
from .auth.account import AccountSnapshot, ModelCatalog, ModelInfo
from .auth.loopback import LoopbackSignIn
from .auth.session import AuthSession, get_session
from .auth.transport import (AccountSuspended, AuthError, AuthUnavailable, SignedOut, SignInCancelled,
                             SignInDeclined, SignInTimedOut, SUSPENDED_MESSAGE)
from .errors import AgentError, InvalidParams, MethodNotFound, SignInRequired
from .jsonrpc import Connection, StdioTransport, stdio_transport
from .mcp import McpServer, McpServerSpec, McpStartError
from .records import Recorder
from .threads import in_thread
from .tools import ToolCatalog
from .turn import Turn

PROTOCOL_VERSION = 1
METHOD_BROWSER = "originshape"
METHOD_DEVICE = "originshape-device"
SIGN_IN_TIMEOUT_S = 600.0
TOKEN_WAIT_S = 8.0
MODELS_WAIT_S = 4.0
MODELS_CACHE_S = 600.0
MAX_SESSIONS = 8
MAX_MCP_SERVERS = 8                 # SolidCraft hands over one
MAX_SYSTEM_APPEND = 32_000          # SolidCraft's note is a few hundred characters
MAX_CLIENT_FIELD = 64
SHUTDOWN_S = 0.8                    # for everything that ends with the process; SolidCraft kills it after 1.2 s
# The website shows SolidCraft running while this client's sign-in was used in the last 3 minutes, and the server
# records a use at most once a minute. Every 45 s, a use lands every 90 s, and one lost call still leaves one inside
# those 3 minutes.
HEARTBEAT_S = 45.0
FALLBACK_MODELS = (ModelInfo("origin1", "Origin1", description="OriginShape's everyday model."),
                   ModelInfo("origin1-super", "Origin1 Super", description="OriginShape's strongest model."))
NEED_SIGN_IN = "Sign in to OriginShape to use Oscar."


@dataclass
class Session:
    id: str
    cwd: str
    model: str
    models: list[ModelInfo]
    system_append: str = ""
    servers: list[McpServer] = field(default_factory=list)
    startup_problems: list[str] = field(default_factory=list)
    told_problems: bool = False
    catalog: ToolCatalog = field(default_factory=ToolCatalog)
    history: list[dict] = field(default_factory=list)
    context: str = ""   # the system prompt's context line, fixed at the first turn (``turn.system_blocks``)
    turn_task: asyncio.Task | None = None
    turns: int = 0      # messages so far
    title: str = ""     # the chat's title and the design's name, for the copy the user shares (``records``)
    design: str = ""
    share_asked: bool = False   # the question about sharing came up in this chat (``sharing``)

    def server(self, name: str) -> McpServer | None:
        return next((s for s in self.servers if s.name == name), None)

    def model_ids(self) -> list[str]:
        return [m.id for m in self.models]

    async def close(self) -> None:
        if self.turn_task is not None and not self.turn_task.done():
            self.turn_task.cancel()
        await asyncio.gather(*(s.close() for s in self.servers), return_exceptions=True)


def _client_field(value: Any) -> str:
    """One field of ``clientInfo`` as this program uses it: printable text, at most ``MAX_CLIENT_FIELD`` characters."""
    if not isinstance(value, str):
        return ""
    return "".join(ch for ch in value if ch.isprintable()).strip()[:MAX_CLIENT_FIELD]


def _model_entry(info: ModelInfo) -> dict:
    return {"modelId": info.id, "name": info.display_name or info.id, "description": info.description}


def _config_options(session: Session) -> list[dict]:
    return [{"id": "model", "name": "Model", "category": "model", "type": "select", "currentValue": session.model,
             "options": [{"value": m.id, "name": m.display_name or m.id, "description": m.description}
                         for m in session.models]}]


class Agent:
    """One ACP connection (one SolidCraft design tab) and its sessions."""

    def __init__(self, transport, *, open_browser=browser.open_detached):
        self.transport = transport
        self.conn = Connection(transport, name="acp", on_request=self.handle_request,
                               on_notification=self.handle_notification)
        self.client_info: dict = {}
        self.sessions: collections.OrderedDict[str, Session] = collections.OrderedDict()
        self._open_browser = open_browser
        self._sign_in_cancel: Any = None          # threading.Event of the running browser sign-in
        self._status_task: asyncio.Task | None = None
        self._label: str | None = None             # the last label sent
        self.recorder = Recorder()
        self._stopping = asyncio.Event()
        self._loop: asyncio.AbstractEventLoop | None = None
        self._handlers = {
            "initialize": self.initialize,
            "authenticate": self.authenticate,
            "logout": self.logout,
            "session/new": self.new_session,
            "session/prompt": self.prompt,
            "session/set_model": self.set_model,
            "session/set_config_option": self.set_config_option,
            "session/set_mode": self.set_mode,
        }

    # -- plumbing -----------------------------------------------------------------------------------------

    @property
    def client_version(self) -> str:
        version = self.client_info.get("version")
        return version if isinstance(version, str) else ""

    def auth(self) -> AuthSession:
        """The sign-in of the configured server. Raises ``AgentError`` for a server URL tokens must not go to."""
        try:
            return get_session()
        except AuthError as e:
            raise AgentError(400, f"The OriginShape server address is not usable: {e}") from None

    async def handle_request(self, method: str, params: Any) -> Any:
        handler = self._handlers.get(method)
        if handler is None:
            raise MethodNotFound(method)
        return await handler(params if isinstance(params, dict) else {})

    async def handle_notification(self, method: str, params: Any) -> None:
        if method == "session/cancel" and isinstance(params, dict):
            self.cancel(str(params.get("sessionId") or ""))

    async def update(self, session_id: str, update: dict) -> None:
        await self.conn.notify("session/update", {"sessionId": session_id, "update": update})

    async def message_chunk(self, session_id: str, text: str) -> None:
        await self.update(session_id, {"sessionUpdate": "agent_message_chunk",
                                       "content": {"type": "text", "text": text}})

    async def thought_chunk(self, session_id: str, text: str) -> None:
        await self.update(session_id, {"sessionUpdate": "agent_thought_chunk",
                                       "content": {"type": "text", "text": text}})

    async def send_label(self, text: str) -> None:
        """``_auth/status_update``: a NOTIFICATION (SolidCraft answers a request of that name with -32601)."""
        self._label = text
        await self.conn.notify("_auth/status_update", {"authStatus": {"kind": "account", "label": text}})

    async def _show_label(self, text: str, only_changes: bool) -> None:
        if not (only_changes and text == self._label):
            await self.send_label(text)

    def status_soon(self, *, force: bool = False) -> None:
        """Refresh the label in the background (``/v1/me`` is cached for 30 s unless ``force``)."""
        if self._status_task is not None and not self._status_task.done():
            if not force:
                return
            self._status_task.cancel()
        self._status_task = asyncio.get_running_loop().create_task(self._refresh_status(force))

    async def _refresh_status(self, force: bool, *, only_changes: bool = False) -> None:
        auth = None
        try:
            auth = self.auth()
            if not await in_thread(auth.has_session):
                await self._show_label(status.signed_out_label(auth.api_url), only_changes)
                return
            snapshot: AccountSnapshot = await in_thread(auth.account, force)
            await self._show_label(status.label(snapshot, api_url=auth.api_url), only_changes)
            if auth.kind == "oauth":
                await in_thread(auth.authorized_request, "POST", "/v1/me/app-installations/report",
                                timeout=(2.0, 3.0),
                                json_body={
                                    "installed_version": self.client_version or None,
                                    "os_name": platform.system()[:80] or None,
                                    "os_version": platform.release()[:120] or None,
                                })
        except SignedOut:
            await self._show_label(status.signed_out_label(auth.api_url if auth is not None else None), only_changes)
        except (AuthError, AgentError) as e:   # offline: keep the label it has
            logs.log_event("status", level="debug", event="not_refreshed", error=type(e).__name__)

    async def _heartbeat(self) -> None:
        """While a chat is open, use the sign-in every ``HEARTBEAT_S`` (see the module docstring)."""
        while True:
            await asyncio.sleep(HEARTBEAT_S)
            if not self.sessions:
                continue
            try:
                await self._heartbeat_refresh()
            except Exception as e:  # noqa: BLE001 - one unreadable answer must not end the heartbeat
                logs.log_event("acp", level="warning", event="heartbeat_failed", error=type(e).__name__)

    async def _heartbeat_refresh(self) -> None:
        """Avoid overlapping the per-agent initial/status refresh with a heartbeat tick."""
        task = self._status_task
        if task is not None and not task.done():
            return
        await self._refresh_status(True, only_changes=True)

    def _on_auth_change(self, event: dict) -> None:
        """``status`` listener (any thread): a sign-out this process did not ask for updates the label too."""
        loop = self._loop
        if loop is None or event.get("signed_in"):
            return
        text = status.signed_out_label(event.get("api_url") if isinstance(event.get("api_url"), str) else None)
        try:
            loop.call_soon_threadsafe(lambda: loop.create_task(self.send_label(text)))
        except RuntimeError:
            pass

    # -- initialize / sign-in -----------------------------------------------------------------------------

    async def initialize(self, params: dict) -> dict:
        info = params.get("clientInfo") if isinstance(params.get("clientInfo"), dict) else {}
        self.client_info = {key: _client_field(info.get(key)) for key in ("name", "title", "version")
                            if _client_field(info.get(key))}
        protocol = params.get("protocolVersion")
        logs.log_event("acp", event="initialize", client=self.client_info.get("name"),
                       client_version=self.client_version, protocol=protocol if isinstance(protocol, int) else None)
        return {
            "protocolVersion": PROTOCOL_VERSION,
            "agentInfo": {"name": identity.APP_ID, "title": "Oscar", "version": __version__},
            "agentCapabilities": {
                "loadSession": False,
                "promptCapabilities": {"image": True, "audio": False, "embeddedContext": True},
                "mcpCapabilities": {"http": False, "sse": False},
                "auth": {"logout": {}},
            },
            "authMethods": [
                {"id": METHOD_BROWSER, "name": "OriginShape", "description": "Opens originshape.design in your browser",
                 "type": "agent"},
                {"id": METHOD_DEVICE, "name": "OriginShape with a code",
                 "description": "For a computer without a browser", "type": "terminal", "args": ["login", "--device"]},
            ],
        }

    async def authenticate(self, params: dict) -> dict:
        method = params.get("methodId")
        if method == METHOD_DEVICE:
            raise SignInRequired("To sign in with a code, run `oscar-solidcraft login --device` in a terminal, then "
                                 "press Connect again.")
        if method != METHOD_BROWSER:
            raise InvalidParams(f"Unknown sign-in method: {str(method)[:60]}")
        if self._sign_in_cancel is not None:
            self._sign_in_cancel.set()   # a second click replaces the first sign-in
        cancel = threading.Event()
        self._sign_in_cancel = cancel
        auth = self.auth()
        flow = LoopbackSignIn(auth.api_url, open_browser=self._open_browser)
        try:
            await in_thread(flow.prepare)
            if not await in_thread(flow.open):
                raise SignInRequired("Oscar couldn't open your browser. Run `oscar-solidcraft login --device` in a "
                                     "terminal, then press Connect again.")
            await self.send_label("Finish signing in in your browser…")
            tokens = await in_thread(flow.wait, cancel, SIGN_IN_TIMEOUT_S)
            await in_thread(auth.complete_sign_in, tokens)
        except AgentError:
            raise
        except SignInCancelled:
            raise SignInRequired("Signing in was cancelled.") from None
        except SignInTimedOut:
            raise SignInRequired("The browser didn't finish signing in within 10 minutes. Try again.") from None
        except SignInDeclined:
            raise SignInRequired("Signing in was declined in the browser.") from None
        except AccountSuspended:
            raise AgentError(403, SUSPENDED_MESSAGE) from None
        except AuthUnavailable:
            raise SignInRequired("Oscar couldn't reach OriginShape to finish signing in. Check your connection and "
                                 "try again.") from None
        except AuthError as e:
            raise SignInRequired(f"Signing in didn't work: {e}") from None
        except OSError:
            raise SignInRequired("Oscar couldn't start the sign-in (no local port was free). Try again.") from None
        finally:
            flow.close()
            if self._sign_in_cancel is cancel:
                self._sign_in_cancel = None
        logs.log_event("acp", event="signed_in", method="browser")
        self.status_soon(force=True)
        return {}

    async def logout(self, params: dict) -> dict:
        auth = self.auth()
        await in_thread(auth.sign_out)
        await self.send_label(status.signed_out_label(auth.api_url))
        return {}

    # -- sessions -----------------------------------------------------------------------------------------

    async def _catalog(self) -> ModelCatalog | None:
        cached = account.cached_models()
        if cached is not None and cached.fetched_at and time.time() - cached.fetched_at < MODELS_CACHE_S:
            return cached
        try:
            return await asyncio.wait_for(in_thread(account.fetch_models), MODELS_WAIT_S)
        except (asyncio.TimeoutError, AuthError) as e:
            logs.log_event("acp", level="warning", event="models_fallback", error=type(e).__name__)
            return cached

    async def _start_servers(self, entries: list, cwd: str) -> tuple[list[McpServer], list[str]]:
        servers: list[McpServer] = []
        problems: list[str] = []
        if len(entries) > MAX_MCP_SERVERS:
            problems.append(f"only the first {MAX_MCP_SERVERS} of {len(entries)} tool servers were started")
            entries = entries[:MAX_MCP_SERVERS]
        for entry in entries:
            try:
                servers.append(McpServer(McpServerSpec.from_acp(entry), cwd=cwd))
            except ValueError as e:
                problems.append(str(e))
        results = await asyncio.gather(*(s.start() for s in servers), return_exceptions=True)
        started = []
        for server, result in zip(servers, results):
            if isinstance(result, BaseException):
                reason = str(result) if isinstance(result, McpStartError) else f"{server.name}: {type(result).__name__}"
                problems.append(reason)
                logs.log_event("mcp", level="warning", event="start_failed", server=server.name, reason=reason)
            else:
                started.append(server)
        return started, problems

    async def new_session(self, params: dict) -> dict:
        cwd = params.get("cwd") if isinstance(params.get("cwd"), str) else ""
        entries = params.get("mcpServers") if isinstance(params.get("mcpServers"), list) else []
        meta = params.get("_meta") if isinstance(params.get("_meta"), dict) else {}
        prompt_meta = meta.get("systemPrompt") if isinstance(meta.get("systemPrompt"), dict) else {}
        append = prompt_meta.get("append") if isinstance(prompt_meta.get("append"), str) else ""
        append = append[:MAX_SYSTEM_APPEND]
        auth = self.auth()
        if not await in_thread(auth.has_session):
            raise SignInRequired(NEED_SIGN_IN)
        loop = asyncio.get_running_loop()
        token = loop.create_task(in_thread(auth.access_token))
        servers_task = loop.create_task(self._start_servers(entries, cwd))
        catalog_task = loop.create_task(self._catalog())
        try:
            await asyncio.wait_for(asyncio.shield(token), TOKEN_WAIT_S)
        except SignedOut as e:
            servers, _ = await servers_task
            await asyncio.gather(*(s.close() for s in servers), return_exceptions=True)
            catalog_task.cancel()
            if e.code == "suspended":
                raise AgentError(403, SUSPENDED_MESSAGE) from None
            raise SignInRequired(NEED_SIGN_IN) from None
        except (asyncio.TimeoutError, AuthError) as e:   # offline or slow: the session opens, the prompt will say
            logs.log_event("acp", level="warning", event="token_not_checked", error=type(e).__name__)
        servers, problems = await servers_task
        catalog = await catalog_task
        models = list(catalog.models) if catalog is not None and catalog.models else list(FALLBACK_MODELS)
        default = catalog.default if catalog is not None and catalog.default in [m.id for m in models] else models[0].id
        session = Session(id=str(uuid.uuid4()), cwd=cwd, model=default, models=models, system_append=append,
                          servers=servers, startup_problems=problems,
                          catalog=ToolCatalog.build([(s.name, s.tools) for s in servers]))
        self.sessions[session.id] = session
        # Establish the initial refresh before _evict can await an MCP shutdown and let the heartbeat run.
        self.status_soon()
        await self._evict()
        logs.log_event("acp", event="session_new", session=session.id, servers=[s.name for s in servers],
                       problems=len(problems), tools=len(session.catalog.entries), model=session.model)
        return {"sessionId": session.id,
                "models": {"currentModelId": session.model, "availableModels": [_model_entry(m) for m in models]},
                "configOptions": _config_options(session)}

    async def _evict(self) -> None:
        """Keep at most ``MAX_SESSIONS``: the oldest idle ones are closed (their MCP servers stopped)."""
        while len(self.sessions) > MAX_SESSIONS:
            victim = next((s for s in self.sessions.values() if s.turn_task is None or s.turn_task.done()), None)
            if victim is None:
                return
            del self.sessions[victim.id]
            await victim.close()

    def _session(self, params: dict) -> Session:
        session = self.sessions.get(str(params.get("sessionId") or ""))
        if session is None:
            raise InvalidParams("This chat has ended. Start a new chat.")
        return session

    async def prompt(self, params: dict) -> dict:
        session = self._session(params)
        if session.turn_task is not None and not session.turn_task.done():   # never two turns on one history
            session.turn_task.cancel()
            await asyncio.gather(session.turn_task, return_exceptions=True)
        share = sharing.command(params.get("prompt"))
        if share is not None:
            await self.message_chunk(session.id, await in_thread(self._share, share))
            return {"stopReason": "end_turn"}
        task = asyncio.get_running_loop().create_task(Turn(self, session, params.get("prompt")).run())
        session.turn_task = task
        try:
            stop = await task
        finally:
            if session.turn_task is task:
                session.turn_task = None
        return {"stopReason": stop}

    def _share(self, wanted: str) -> str:
        """``/share``, ``/share on`` and ``/share off`` (blocking: the account may be asked for)."""
        auth = self.auth()
        try:
            snapshot = auth.account()
        except AuthError:   # offline or signed out: the stored sign-in still says whose answer it is
            snapshot = auth.cached_snapshot()
        return sharing.run_command(wanted, auth.api_url, auth.email if auth.has_session() else "",
                                   needs_terms=snapshot is not None and snapshot.needs_terms,
                                   app_url=snapshot.link_app if snapshot is not None else "")

    def cancel(self, session_id: str) -> None:
        session = self.sessions.get(session_id)
        if session is not None and session.turn_task is not None and not session.turn_task.done():
            logs.log_event("acp", event="cancel", session=session_id)
            session.turn_task.cancel()

    async def set_model(self, params: dict) -> dict:
        session = self._session(params)
        model = params.get("modelId")
        if model not in session.model_ids():
            raise InvalidParams(f"Unknown model: {str(model)[:60]}")
        session.model = model
        return {}

    async def set_config_option(self, params: dict) -> dict:
        session = self._session(params)
        if params.get("configId") != "model":
            raise InvalidParams(f"Unknown option: {str(params.get('configId'))[:60]}")
        value = params.get("value")
        if value not in session.model_ids():
            raise InvalidParams(f"Unknown model: {str(value)[:60]}")
        session.model = value
        return {"configOptions": _config_options(session)}

    async def set_mode(self, params: dict) -> dict:
        return {}

    # -- lifecycle ----------------------------------------------------------------------------------------

    def stop(self) -> None:
        self._stopping.set()

    async def run(self) -> None:
        self._loop = asyncio.get_running_loop()
        self._loop.set_exception_handler(_task_failed)
        status.install_hooks()
        status.add_listener(self._on_auth_change)
        if sys.platform != "win32":
            try:
                self._loop.add_signal_handler(signal.SIGTERM, self.stop)
            except (NotImplementedError, RuntimeError):
                pass
        serve = self._loop.create_task(self.conn.serve())
        stopping = self._loop.create_task(self._stopping.wait())
        heartbeat = self._loop.create_task(self._heartbeat())
        logs.log_event("acp", event="start", version=__version__)
        try:
            await asyncio.wait({serve, stopping}, return_when=asyncio.FIRST_COMPLETED)
        finally:
            heartbeat.cancel()
            status.remove_listener(self._on_auth_change)
            await self.shutdown()
            for task in (serve, stopping):
                task.cancel()

    async def shutdown(self) -> None:
        """Cancel turns and the sign-in, stop every MCP server, send what is left of a shared chat; bounded so the
        process ends within a second."""
        if self._sign_in_cancel is not None:
            self._sign_in_cancel.set()
        sessions = list(self.sessions.values())
        self.sessions.clear()
        ends = asyncio.get_running_loop().time() + SHUTDOWN_S
        running = [s.turn_task for s in sessions if s.turn_task is not None]
        closing = asyncio.gather(*(s.close() for s in sessions), return_exceptions=True)
        if running:   # each one hands its record over as it ends
            await asyncio.wait(running, timeout=SHUTDOWN_S / 2)
        await in_thread(self.recorder.close, max(0.0, ends - asyncio.get_running_loop().time()))
        try:
            await asyncio.wait_for(closing, max(0.05, ends - asyncio.get_running_loop().time()))
        except asyncio.TimeoutError:
            pass
        await self.conn.close()
        if isinstance(self.transport, StdioTransport):
            self.transport.flush(0.2)
        logs.log_event("acp", event="stop")


def _task_failed(loop: asyncio.AbstractEventLoop, context: dict) -> None:
    """asyncio's report of an exception nobody awaited, in the log instead of a traceback on stderr."""
    error = context.get("exception")
    logs.log_event("python", level="error", event="task_failed", error=type(error).__name__ if error else "")


def _thread_failed(args: Any) -> None:
    logs.log_event("python", level="error", event="thread_failed", thread=getattr(args.thread, "name", ""),
                   error=getattr(args.exc_type, "__name__", ""))


def _warned(message: Any, category: type, filename: str, lineno: int, file: Any = None, line: Any = None) -> None:
    logs.log_event("python", level="warning", event="warning", category=category.__name__)


def quiet_stderr() -> None:
    """Send tracebacks of threads and Python warnings to the log (their type only), never to stderr."""
    threading.excepthook = _thread_failed
    warnings.showwarning = _warned


def run_agent() -> int:
    """``oscar-solidcraft`` with no arguments: serve ACP on stdin/stdout until EOF.

    Ends with ``os._exit``: the stdin reader thread may still be blocked in a read, and an ordinary interpreter
    shutdown would then wait on (or fail to lock) stdin. Everything worth keeping is written by then. A crash is
    logged by type and ends the process with status 1, without a traceback on stderr."""
    quiet_stderr()
    code = 0
    agent = Agent(stdio_transport())
    try:
        asyncio.run(agent.run())
    except KeyboardInterrupt:
        pass
    except Exception as e:  # noqa: BLE001 - the user would see the traceback's last lines in SolidCraft
        logs.log_event("acp", level="error", event="crashed", error=type(e).__name__)
        try:
            sys.stderr.write(f"oscar-solidcraft stopped after an internal error ({type(e).__name__}).\n")
        except (OSError, ValueError):
            pass
        code = 1
    try:
        sys.stderr.flush()
    except (OSError, ValueError):
        pass
    os._exit(code)
