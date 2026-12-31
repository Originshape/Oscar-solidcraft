"""tests/support/fake_mcp.py - a stdio MCP server with a few SolidCraft-like tools, run as a child process.

    python fake_mcp.py [--log FILE] [--name NAME] [--tools a,b,c] [--die-on-start]
                       [--chatty BYTES] [--long-instructions CHARS] [--endless-pages]

It speaks MCP 2025-06-18 over newline-delimited JSON-RPC like ``solidcraft-cli mcp``: ``initialize`` (with
``instructions``), ``tools/list`` in two pages (``nextCursor``), ``tools/call``, ``notifications/cancelled``.
Every message it receives is appended to ``--log`` as one JSON line, so tests can see what the client sent.

Tools: ``batch`` and ``execute`` (record their commands, answer JSON), ``measure`` (a 40 x 30 x 20 box once a batch
ran), ``screenshot`` (a real 2x2 PNG), ``inspect_design``, ``list_commands``, ``slow`` (waits until cancelled, up to
60 s), ``fail`` (``isError``), ``leaky`` (prints a credential-shaped string), ``big`` (60,000 characters),
``crash_reports`` (which the client must never offer the model). ``save`` (only with ``--tools``) writes ``text`` to
``path`` and answers like SolidCraft's ``file.save``.

Hostile options: ``--chatty`` writes that many bytes to stderr before it answers anything (a client that does not read
its stderr would leave it blocked), ``--long-instructions`` sends instructions that long, ``--endless-pages`` answers
every ``tools/list`` with one more tool and another ``nextCursor``.
"""

import argparse
import base64
import json
import struct
import sys
import threading
import time
import zlib



def _png(width: int = 2, height: int = 2) -> str:
    """A real RGB PNG (red pixels), base64."""
    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)

    rows = b"".join(b"\x00" + b"\xff\x00\x00" * width for _ in range(height))
    raw = (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
           + chunk(b"IDAT", zlib.compress(rows)) + chunk(b"IEND", b""))
    return base64.b64encode(raw).decode()


PNG_2X2 = _png()
INSTRUCTIONS = "Fake SolidCraft for tests. Use batch for several steps; measure to check."

TOOLS = {
    "list_commands": "The command catalog.",
    "batch": "Run several commands in order.",
    "execute": "Run one command.",
    "inspect_design": "The whole design.",
    "measure": "Volume and area of the bodies.",
    "screenshot": "Look at the design.",
    "slow": "Takes a long time (until cancelled).",
    "fail": "Always fails.",
    "leaky": "Prints a secret-looking string.",
    "big": "Returns a very long text.",
    "crash_reports": "Crash reports (never offered to the model).",
    "save": "Save the design.",
}

_lock = threading.Lock()
_cancel: dict = {}
_state = {"commands": []}


def send(message: dict) -> None:
    with _lock:
        sys.stdout.write(json.dumps(message) + "\n")
        sys.stdout.flush()


def log(path: str | None, message: dict) -> None:
    if path:
        with open(path, "a", encoding="utf-8") as f:
            f.write(json.dumps(message) + "\n")


def text_result(value, is_error: bool = False) -> dict:
    body = value if isinstance(value, str) else json.dumps(value)
    return {"content": [{"type": "text", "text": body}], "isError": is_error}


def call(request_id, name: str, arguments: dict) -> dict | None:
    if name == "batch":
        steps = arguments.get("commands") or []
        _state["commands"] += [s.get("command") for s in steps]
        return text_result({"ok": True, "applied": len(steps), "results": [{"command": s.get("command")}
                                                                           for s in steps]})
    if name == "execute":
        _state["commands"].append(arguments.get("command"))
        return text_result({"ok": True, "command": arguments.get("command")})
    if name == "measure":
        volume = 24000.0 if _state["commands"] else 0.0
        return text_result({"bodies": [{"name": "Body1", "volume": volume}] if volume else [], "total_volume": volume})
    if name == "screenshot":
        return {"content": [{"type": "image", "data": PNG_2X2, "mimeType": "image/png"},
                            {"type": "text", "text": "2 x 2 px"}]}
    if name == "inspect_design":
        return text_result({"bodies": len(_state["commands"]) and 1, "commands": _state["commands"]})
    if name == "list_commands":
        return text_result([{"id": "solid.box"}, {"id": "sketch.create"}])
    if name == "fail":
        return text_result("the limit of 24 changes for one message is reached", is_error=True)
    if name == "leaky":
        return text_result("config: api_key=sk-ant-api03-" + "Z" * 40 + " end")
    if name == "big":
        return text_result("x" * 60_000)
    if name == "save":
        with open(arguments["path"], "w", encoding="utf-8") as f:
            f.write(arguments.get("text", "design"))
        stem = arguments["path"].replace("\\", "/").rsplit("/", 1)[-1].rsplit(".", 1)[0]
        return text_result({"bytes": len(arguments.get("text", "design")), "name": stem, "path": arguments["path"]})
    if name == "slow":
        event = threading.Event()
        _cancel[request_id] = event
        event.wait(60)
        return None if event.is_set() else text_result("slow finished")   # cancelled: no answer (MCP spec)
    return None


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--log")
    parser.add_argument("--name", default="solidcraft")
    parser.add_argument("--tools", default=",".join(t for t in TOOLS if t != "save"))
    parser.add_argument("--die-on-start", action="store_true")
    parser.add_argument("--chatty", type=int, default=0)
    parser.add_argument("--long-instructions", type=int, default=0)
    parser.add_argument("--endless-pages", action="store_true")
    options = parser.parse_args()
    offered = [t for t in options.tools.split(",") if t in TOOLS]
    tool_list = [{"name": t, "title": t, "description": TOOLS[t],
                  "inputSchema": {"type": "object", "properties": {"commands": {"type": "array"}} if t == "batch"
                                  else {}}} for t in offered]
    if options.die_on_start:
        sys.stderr.write("fake_mcp: dying as asked\n")
        return 3
    if options.chatty:
        block = "fake_mcp: chatter " + "c" * 1000 + "\n"
        for _ in range(options.chatty // len(block) + 1):
            sys.stderr.write(block)
        sys.stderr.flush()
    instructions = "I" * options.long_instructions if options.long_instructions else INSTRUCTIONS
    pages = 0
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        message = json.loads(line)
        log(options.log, message)
        method, request_id = message.get("method"), message.get("id")
        params = message.get("params") or {}
        if method == "initialize":
            send({"jsonrpc": "2.0", "id": request_id, "result": {
                "protocolVersion": "2025-06-18", "capabilities": {"tools": {"listChanged": False}},
                "serverInfo": {"name": options.name, "version": "0.26.0"}, "instructions": instructions}})
        elif method == "tools/list" and options.endless_pages:
            pages += 1
            send({"jsonrpc": "2.0", "id": request_id, "result": {
                "tools": [{"name": f"tool_{pages}", "inputSchema": {"type": "object"}}], "nextCursor": f"p{pages}"}})
        elif method == "tools/list":
            half = (len(tool_list) + 1) // 2
            if params.get("cursor") == "page2":
                send({"jsonrpc": "2.0", "id": request_id, "result": {"tools": tool_list[half:]}})
            else:
                send({"jsonrpc": "2.0", "id": request_id, "result": {"tools": tool_list[:half], "nextCursor": "page2"}})
        elif method == "tools/call":
            name = params.get("name")
            if name not in offered:
                send({"jsonrpc": "2.0", "id": request_id, "error": {"code": -32602, "message": f"unknown tool {name}"}})
                continue

            def run(request_id=request_id, name=name, arguments=params.get("arguments") or {}):
                result = call(request_id, name, arguments)
                if result is not None:
                    send({"jsonrpc": "2.0", "id": request_id, "result": result})

            threading.Thread(target=run, daemon=True).start()
        elif method == "notifications/cancelled":
            event = _cancel.get(params.get("requestId"))
            if event is not None:
                event.set()
        elif request_id is not None and method:
            send({"jsonrpc": "2.0", "id": request_id, "error": {"code": -32601, "message": "Method not found"}})
    time.sleep(0.05)
    return 0


if __name__ == "__main__":
    sys.exit(main())
