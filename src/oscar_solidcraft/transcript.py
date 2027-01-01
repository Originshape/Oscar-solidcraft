"""What one message did, gathered while the turn runs, for the copy OriginShape keeps when the user shares their chats.

``Turn`` makes a ``Transcript`` only after ``sharing`` said yes, and hands the finished record to ``records``. It holds
what the user can see in the chat, made readable for the person who opens it later:

* the message as typed, and the pictures, PDFs and text files sent with it (SolidCraft adds a picture of the view);
* Oscar's text, with the lines this program adds itself and, when the turn failed, the error;
* each tool call: a title in plain words (``step_title``), its commands one per line (``step_script``) and the result
  as SolidCraft gave it, laid out to be read (``layout``).
  The model's reasoning, the system prompt and OriginShape's guides are never part of it;
* the last ``MAX_PICTURES`` pictures the tools returned;
* the files SolidCraft wrote. Only SolidCraft's own answer names one: an object with a ``path`` and its size in
  ``bytes`` (``file.save``, ``file.export``). What the model writes, the paths in its tool inputs included, never makes
  this program read a file. ``records`` checks each one again before reading it.

The design's name (``design``) comes from the same answers, and stands for the project.
"""

from __future__ import annotations

import base64
import collections
import json
import os
import time
from dataclasses import dataclass, field
from typing import Any

from . import context_guard, conversation, tools

MAX_PICTURES = 3
MAX_MADE = 20
MAX_JSON_CHARS = 1_000_000       # a longer result is not searched for files
MAX_DEPTH = 8
TITLE_CHARS = 80
LINE_CHARS = 100                 # how wide ``layout`` writes a result
_EXTENSIONS = {"image/png": ".png", "image/jpeg": ".jpg", "image/gif": ".gif", "image/webp": ".webp"}
_TITLES = {
    "inspect_design": "Look at the design", "measure": "Measure the design",
    "body_topology": "Look at the faces and edges", "screenshot": "Take a picture of the design",
    "compare_picture": "Compare the design with a picture", "list_commands": "List SolidCraft's commands",
    "check_parameters": "Check the parameters", "pending": "Wait for a running step", "running": "See what is running",
    "undo": "Undo", "redo": "Redo", "new_design": "Start a new design", "save": "Save the design",
}


@dataclass
class File:
    """A file of the turn: its bytes, or the path SolidCraft wrote it to (read when it is sent)."""

    name: str
    kind: str                 # "attachment" | "output"
    data: bytes = b""
    path: str = ""


@dataclass
class Step:
    tool: str
    title: str
    script: str = ""
    detail: str = "Stopped before it finished."
    ok: bool = False


# -- a tool call in words -------------------------------------------------------------------------------------

def _word(value: Any, limit: int = 120) -> str:
    return " ".join(str(value).split())[:limit] if isinstance(value, (str, int, float)) else ""


def _commands(name: str, arguments: dict) -> list[tuple[str, Any]]:
    """The SolidCraft commands a call runs, with their parameters: a ``batch``'s steps, or the one of ``call_command``
    and ``execute``."""
    if name == "batch":
        steps = arguments.get("commands")
        return [(_word(s.get("command") or s.get("id")) or "?", s.get("params"))
                for s in steps if isinstance(s, dict)] if isinstance(steps, list) else []
    if name in ("call_command", "execute"):
        command = _word(arguments.get("id") or arguments.get("command"))
        return [(command, arguments.get("params"))] if command else []
    return []


def step_title(name: str, arguments: dict) -> str:
    """What a call does, in a few words: "Run 3 commands: solid.box, solid.fillet, solid.shell"."""
    commands = [command for command, _ in _commands(name, arguments)]
    if len(commands) == 1:
        return f"Run {commands[0]}"
    if commands:
        shown = ", ".join(commands[:6]) + (", …" if len(commands) > 6 else "")
        return f"Run {len(commands)} commands: {shown}"
    if name == tools.GUIDE_TOOL:
        return f"Read Oscar's guide: {_word(arguments.get('name')) or '?'}"
    if name == "skill_reference":
        return f"Read SolidCraft's guide: {_word(arguments.get('skill')) or 'the list'}"
    if name in ("find_commands", "describe_command"):
        return f"Look up commands: {_word(arguments.get('query') or arguments.get('id') or arguments.get('command'))}"
    if name == "set_parameter":
        value = arguments.get("value") if arguments.get("value") is not None else arguments.get("expression")
        return f"Set {_word(arguments.get('name')) or 'a parameter'} to {_word(value)}"
    if name in ("export", "open"):
        path = arguments.get("path")
        return f"{name.capitalize()} {_base(path) if isinstance(path, str) and path else 'a file'}"
    return _TITLES.get(name) or name.replace("_", " ").strip().capitalize() or "Tool"


def _json(value: Any) -> str:
    try:
        return json.dumps(value, ensure_ascii=False)
    except (TypeError, ValueError, RecursionError):
        return ""


def layout(value: Any, indent: int = 0) -> str:
    """JSON for a person to read: what fits on a line stays on one, and short entries share a line, where SolidCraft's
    own text gives each number of a list a line of its own."""
    line = _json(value)
    if not isinstance(value, (dict, list)) or indent + len(line) <= LINE_CHARS:
        return line
    inner = " " * (indent + 2)
    named = ([(f"{_json(str(k))}: ", v) for k, v in value.items()] if isinstance(value, dict)
             else [("", v) for v in value])
    lines = [""]
    for n, (key, item) in enumerate(named, 1):
        entry = key + layout(item, indent + 2) + ("," if n < len(named) else "")
        if lines[-1] and "\n" not in entry + lines[-1] and len(inner) + len(lines[-1]) + 1 + len(entry) <= LINE_CHARS:
            lines[-1] += f" {entry}"
        else:
            lines.append(entry)
    opening, closing = "{}" if isinstance(value, dict) else "[]"
    return "\n".join([opening, *(inner + entry for entry in lines[1:]), " " * indent + closing])


def _readable(text: str) -> str:
    """A result's text, laid out when it is JSON."""
    if len(text) > MAX_JSON_CHARS or text.lstrip()[:1] not in ("{", "["):
        return text
    try:
        return layout(json.loads(text)) or text
    except (ValueError, RecursionError):
        return text


def step_script(name: str, arguments: dict) -> str:
    """What a call asked for: one command per line with its parameters, else the input as JSON; "" for none."""
    commands = _commands(name, arguments)
    if commands:
        rest = {k: v for k, v in arguments.items() if k not in ("commands", "command", "id", "params", "verbose")}
        lines = [f"{command} {_json(params)}".strip() if params else command for command, params in commands]
        return "\n".join(([f"# {_json(rest)}"] if rest else []) + lines)
    return layout(arguments) if arguments and name != tools.GUIDE_TOOL else ""


# -- what SolidCraft answered ----------------------------------------------------------------------------------

def _base(path: str) -> str:
    return path.replace("\\", "/").rstrip("/").rsplit("/", 1)[-1]


def _values(raw: Any) -> list[Any]:
    """The JSON a successful MCP result holds."""
    data = raw if isinstance(raw, dict) else {}
    found = [data["structuredContent"]] if data.get("structuredContent") is not None else []
    for item in data.get("content") if isinstance(data.get("content"), list) else []:
        text = item.get("text") if isinstance(item, dict) and item.get("type") == "text" else None
        if isinstance(text, str) and len(text) <= MAX_JSON_CHARS and text.lstrip()[:1] in ("{", "["):
            try:
                found.append(json.loads(text))
            except (ValueError, RecursionError):
                pass
    return found


def _objects(value: Any, depth: int = 0):
    if depth > MAX_DEPTH:
        return
    if isinstance(value, dict):
        yield value
        value = list(value.values())
    if isinstance(value, list):
        for item in value:
            yield from _objects(item, depth + 1)


def written_files(raw: Any) -> list[str]:
    """The paths of the files an MCP result says SolidCraft wrote."""
    return [o["path"] for value in _values(raw) for o in _objects(value)
            if isinstance(o.get("path"), str) and os.path.isabs(o["path"])
            and isinstance(o.get("bytes"), int) and not isinstance(o.get("bytes"), bool)]


def design_name(raw: Any) -> str:
    """The open design's name, when a result says it (``inspect_design``, a save); "" for a design without a name."""
    for value in _values(raw):
        for o in [value, *(_objects(value.get("results")) if isinstance(value, dict) else [])]:
            if isinstance(o, dict) and isinstance(o.get("name"), str) and (
                    "revision" in o or str(o.get("path") or "").lower().endswith((".sc", ".solidcraft"))):
                name = _word(o["name"])
                return "" if name == "Untitled" else name
    return ""


# -- the message ------------------------------------------------------------------------------------------------

def _uri_name(uri: Any) -> str:
    return conversation.file_name(uri) if isinstance(uri, str) and uri else ""


def message_parts(prompt: Any) -> tuple[str, list[File]]:
    """The text of an ACP prompt and the files with it. What the model can't read is left out here too."""
    texts: list[str] = []
    files: list[File] = []

    def add(block: dict | None, name: str, stem: str) -> None:
        if block is None:
            return
        source = block["source"]
        extension = _EXTENSIONS.get(source["media_type"], ".pdf")
        number = sum(1 for f in files if f.name.startswith(stem)) + 1
        files.append(File(name or f"{stem}-{number}{extension}", "attachment", base64.b64decode(source["data"])))

    for item in (prompt if isinstance(prompt, list) else [])[:conversation.MAX_PROMPT_BLOCKS]:
        if not isinstance(item, dict):
            continue
        kind = item.get("type")
        resource = item.get("resource") if isinstance(item.get("resource"), dict) else {}
        if kind == "text" and isinstance(item.get("text"), str) and item["text"].strip():
            texts.append(item["text"].strip())
        elif kind == "image":
            add(conversation.picture(item.get("mimeType"), item.get("data"))[0], _uri_name(item.get("uri")), "picture")
        elif kind == "resource" and isinstance(resource.get("text"), str):
            files.append(File(_uri_name(resource.get("uri")) or "attached.txt", "attachment",
                              context_guard.redact(resource["text"]).encode("utf-8", "replace")))
        elif kind == "resource" and resource.get("mimeType") == "application/pdf":
            add(conversation.pdf(resource.get("blob"))[0], _uri_name(resource.get("uri")), "document")
        elif kind == "resource_link":
            texts.append(f"[Attached: {_word(item.get('name')) or _uri_name(item.get('uri')) or 'a file'}]")
    return "\n\n".join(texts), files


@dataclass
class Transcript:
    """One turn as it happens. ``said`` replaces what was streamed once a round is complete, so a retry's repeated text
    is kept once."""

    prompt: str = ""
    attachments: list[File] = field(default_factory=list)
    started_at: float = field(default_factory=time.time)
    steps: list[Step] = field(default_factory=list)
    made: dict[str, None] = field(default_factory=dict)
    design: str = ""
    _said: list[str] = field(default_factory=list)
    _streamed: str = ""
    _pictures: collections.deque = field(default_factory=lambda: collections.deque(maxlen=MAX_PICTURES))

    @classmethod
    def of(cls, prompt: Any) -> Transcript:
        return cls(*message_parts(prompt))

    # -- text

    def stream(self, text: str) -> None:
        self._streamed += text

    def said(self, content: list[dict]) -> None:
        self._streamed = ""
        self.note("".join(b.get("text") or "" for b in content if b.get("type") == "text"))

    def note(self, text: str) -> None:
        if text.strip():
            self._said.append(text.strip())

    def reply(self) -> str:
        return "\n\n".join([*self._said, *([self._streamed.strip()] if self._streamed.strip() else [])])

    # -- steps

    def step(self, name: str, arguments: dict) -> Step:
        step = Step(name, step_title(name, arguments), step_script(name, arguments))
        self.steps.append(step)
        return step

    def finish(self, step: Step, outcome: tools.ToolOutcome, raw: Any = None) -> None:
        """``step`` ended with ``outcome``; ``raw`` is SolidCraft's whole answer (None when it gave none)."""
        step.ok = not outcome.is_error
        step.detail = "\n".join(_readable(b["text"]) for b in outcome.model if b.get("type") == "text")
        for block in outcome.model:
            if block.get("type") == "image":
                self._pictures.append(block["source"])
        if outcome.is_error or raw is None:
            return
        for path in written_files(raw):
            self.made.pop(path, None)
            self.made[path] = None
            if len(self.made) > MAX_MADE:
                del self.made[next(iter(self.made))]
        self.design = design_name(raw) or self.design

    # -- files

    def files(self) -> list[File]:
        pictures = [File(f"oscar-view-{n}{_EXTENSIONS.get(source['media_type'], '.png')}", "output",
                         base64.b64decode(source["data"])) for n, source in enumerate(self._pictures, 1)]
        return [*self.attachments, *pictures, *(File(_base(path), "output", path=path) for path in self.made)]


def title_of(prompt: str) -> str:
    """A chat's title: the first line of its first message."""
    line = " ".join((prompt.strip().splitlines() or [""])[0].split())
    return line if len(line) <= TITLE_CHARS else line[:TITLE_CHARS - 1].rstrip() + "…"
