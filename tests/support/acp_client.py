"""tests/support/acp_client.py - drive ``python -m oscar_solidcraft`` exactly as SolidCraft does.

``AcpProcess`` starts the agent with its own environment, writes JSON-RPC lines to its stdin and reads its stdout on
a thread. Every stdout line is kept raw (``lines``) so a test can prove nothing but JSON-RPC ever reached it;
stderr goes to a file (``stderr_text()``), like the lines SolidCraft shows the user.

    with AcpProcess(env) as agent:
        agent.request("initialize", {...})              # -> the response object (result or error)
        agent.notify("session/cancel", {...})
        agent.updates(session_id)                       # session/update notifications seen so far
        agent.labels()                                  # _auth/status_update labels seen so far

``agent.answers`` is what the user picks when the agent asks something (``session/request_permission``): an option id,
"cancelled", "wait" (never answered) or None (a SolidCraft that can't ask: -32601), after ``answer_after`` seconds.
``agent.questions`` holds what was asked.
"""

import itertools
import json
import os
import subprocess
import sys
import threading
import time

INITIALIZE = {"protocolVersion": 1,
              "clientCapabilities": {"fs": {"readTextFile": False, "writeTextFile": False}, "terminal": False,
                                     "auth": {"terminal": True}, "_meta": {"terminal-auth": True}},
              "clientInfo": {"name": "solidcraft", "title": "SolidCraft", "version": "0.26.0"}}
SYSTEM_NOTE = ("You are inside SolidCraft. Use the solidcraft-app tools: list_commands, batch, execute, inspect_design, "
               "measure, screenshot, set_parameter, undo. Prefer one batch. Don't use shell or file tools.")


class AcpProcess:
    def __init__(self, env: dict, *, cwd: str | None = None, args: list[str] | None = None):
        self.env = env
        self.cwd = cwd
        self.args = args or []
        self.lines: list[str] = []
        self.messages: list[dict] = []
        self._ids = itertools.count(1)
        self._cond = threading.Condition()
        self.answers: str | None = None
        self.answer_after = 0.8
        self.questions: list[dict] = []
        self.proc: subprocess.Popen | None = None
        self.stderr_path = os.path.join(env["ORIGINSHAPE_HOME"], f"agent-stderr-{time.monotonic_ns()}.txt")

    def __enter__(self) -> "AcpProcess":
        os.makedirs(os.path.dirname(self.stderr_path), exist_ok=True)
        self._stderr = open(self.stderr_path, "wb")
        self.proc = subprocess.Popen([sys.executable, "-m", "oscar_solidcraft", *self.args], stdin=subprocess.PIPE,
                                     stdout=subprocess.PIPE, stderr=self._stderr, env=self.env, cwd=self.cwd)
        threading.Thread(target=self._read, daemon=True).start()
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    def _read(self) -> None:
        for raw in self.proc.stdout:
            line = raw.decode("utf-8", "replace").rstrip("\n")
            with self._cond:
                self.lines.append(line)
                try:
                    message = json.loads(line)
                    self.messages.append(message)
                    if isinstance(message, dict) and "method" in message and "id" in message:
                        self.questions.append(message)
                        threading.Thread(target=self._answer, args=(message,), daemon=True).start()
                except ValueError:
                    pass
                self._cond.notify_all()

    def _answer(self, message: dict) -> None:
        if self.answers == "wait":
            return
        reply: dict = {"jsonrpc": "2.0", "id": message["id"]}
        if self.answers is None or message["method"] != "session/request_permission":
            reply["error"] = {"code": -32601, "message": "Method not found"}
        else:
            time.sleep(self.answer_after)
            reply["result"] = {"outcome": {"outcome": "cancelled"} if self.answers == "cancelled"
                               else {"outcome": "selected", "optionId": self.answers}}
        try:
            self.send(reply)
        except (OSError, ValueError, AttributeError):   # the agent is gone
            pass

    def send(self, message: dict) -> None:
        self.proc.stdin.write((json.dumps(message) + "\n").encode())
        self.proc.stdin.flush()

    def request_async(self, method: str, params: dict | None = None) -> int:
        request_id = next(self._ids)
        self.send({"jsonrpc": "2.0", "id": request_id, "method": method, "params": params or {}})
        return request_id

    def wait_for(self, predicate, timeout: float = 20.0):
        deadline = time.monotonic() + timeout
        with self._cond:
            while True:
                for message in self.messages:
                    if predicate(message):
                        return message
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise TimeoutError(f"nothing matched within {timeout} s; last lines: {self.lines[-5:]}")
                self._cond.wait(remaining)

    def response(self, request_id: int, timeout: float = 20.0) -> dict:
        return self.wait_for(lambda m: m.get("id") == request_id and "method" not in m, timeout)

    def request(self, method: str, params: dict | None = None, timeout: float = 20.0) -> dict:
        return self.response(self.request_async(method, params), timeout)

    def notify(self, method: str, params: dict | None = None) -> None:
        self.send({"jsonrpc": "2.0", "method": method, "params": params or {}})

    def notifications(self, method: str) -> list[dict]:
        with self._cond:
            return [m for m in self.messages if m.get("method") == method and "id" not in m]

    def updates(self, session_id: str | None = None) -> list[dict]:
        return [m["params"]["update"] for m in self.notifications("session/update")
                if session_id is None or m["params"].get("sessionId") == session_id]

    def labels(self) -> list[str]:
        return [m["params"]["authStatus"]["label"] for m in self.notifications("_auth/status_update")]

    def text(self, session_id: str, kind: str = "agent_message_chunk") -> str:
        return "".join(u["content"]["text"] for u in self.updates(session_id) if u.get("sessionUpdate") == kind)

    def initialize(self) -> dict:
        return self.request("initialize", INITIALIZE)

    def new_session(self, mcp_servers: list | None = None, cwd: str = "/tmp") -> dict:
        return self.request("session/new", {"cwd": cwd, "mcpServers": mcp_servers or [],
                                            "_meta": {"systemPrompt": {"append": SYSTEM_NOTE}}}, timeout=30)

    def close(self, timeout: float = 5.0) -> float:
        """Close stdin (what SolidCraft does first) and wait; returns how long the agent took to exit."""
        if self.proc is None:
            return 0.0
        start = time.monotonic()
        try:
            self.proc.stdin.close()
        except OSError:
            pass
        try:
            self.proc.wait(timeout)
        except subprocess.TimeoutExpired:
            self.proc.kill()
            self.proc.wait()
        took = time.monotonic() - start
        self._stderr.close()
        self.proc = None
        return took

    def stderr_text(self) -> str:
        with open(self.stderr_path, encoding="utf-8", errors="replace") as f:
            return f.read()
