"""The tools the model sees, and how their results travel back to the model and to SolidCraft's chat.

* Names: the MCP name as it is. The Messages API wants ``^[a-zA-Z0-9_-]{1,64}$``, so other characters become ``_``;
  when two servers offer the same name, each copy is called ``<server>__<tool>``.
* ``crash_reports`` is left out: SolidCraft's chat refuses it anyway (its gate blocks ``diagnostics.*``).
* ``oscar_guide`` belongs to the OriginShape server, which adds it to every request and fills in its results; an MCP
  tool of that name is renamed so the two never meet.
* Cards: SolidCraft builds a tool card's summary from its title (``mcp__<server>__<tool>``), ``rawInput`` and the
  result text, which it parses as JSON. So titles use the MCP names, and result text is passed on as it came.

A tool server is not trusted to be small or well-formed; every tool definition is sent with every model request, and
every result stays in the conversation:

* The catalog keeps at most ``MAX_TOOLS`` tools and ``MAX_TOOLS_BYTES`` of definitions in all. A tool whose own name
  is not short printable text, or whose input schema is over ``MAX_SCHEMA_BYTES``, is left out; a description is
  clipped to ``MAX_DESCRIPTION_CHARS``.
* A result passes on at most ``MAX_RESULT_ITEMS`` content blocks, ``MAX_RESULT_CHARS`` of text for the model,
  ``MAX_RESULT_IMAGES`` pictures of at most ``MAX_IMAGE_BYTES`` each and ``MAX_RESULT_IMAGE_BYTES`` together (each one
  checked: valid base64, really the format it claims), and a card of at most ``MAX_CARD_BYTES`` (SolidCraft drops
  longer lines). Whatever is left out is named in a short note, so the model knows.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any

from . import context_guard, conversation

GUIDE_TOOL = "oscar_guide"
GUIDE_PLACEHOLDER = "Supplied by the OriginShape server."
EXCLUDED = frozenset({"crash_reports"})
MAX_RESULT_CHARS = 50_000            # per tool result, for the model
MAX_CARD_TEXT = 64 * 1024            # SolidCraft parses at most 64 KiB of a card's result
MAX_CARD_IMAGE_B64 = 4 * 1024 * 1024  # SolidCraft drops lines over 8 MiB: big pictures go to the model only
MAX_CARD_BYTES = 6 * 1024 * 1024     # one card in all, well under SolidCraft's 8 MiB line
MAX_RESULT_ITEMS = 100               # content blocks read from one result
MAX_RESULT_IMAGES = 8                # pictures passed on from one result
MAX_IMAGE_BYTES = conversation.MAX_IMAGE_BYTES          # one picture, decoded
MAX_RESULT_IMAGE_BYTES = 16 * 1024 * 1024               # every picture of one result, decoded
MAX_ERROR_CHARS = 2_000              # an error a tool server sends instead of a result
MAX_TOOLS = 200                      # SolidCraft offers 19
MAX_TOOL_NAME_CHARS = 128            # a tool's own name (the model's copy is cut to 64)
MAX_DESCRIPTION_CHARS = 8_000        # SolidCraft's longest is about 1,200
MAX_SCHEMA_BYTES = 32 * 1024         # SolidCraft's largest is about 1,500
MAX_TOOLS_BYTES = 256 * 1024         # every definition together (SolidCraft's: about 30 KB)
MODEL_IMAGE_TYPES = conversation.MODEL_IMAGE_TYPES
_NAME_OK = re.compile(r"[a-zA-Z0-9_-]{1,64}")

READ_TOOLS = frozenset({"inspect_design", "measure", "list_commands", "describe_command", "body_topology",
                        "screenshot", "running", "pending", "skill_reference"})
EDIT_TOOLS = frozenset({"batch", "execute", "set_parameter", "undo", "redo", "new_design", "open"})


def tool_kind(name: str) -> str:
    """ACP ``kind`` of a tool card: ``read``, ``edit`` or ``other``."""
    if name in READ_TOOLS or name.startswith(("inspect", "measure", "list_", "describe")):
        return "read"
    if name in EDIT_TOOLS:
        return "edit"
    return "other"


def _clean_name(text: str) -> str:
    return re.sub(r"[^a-zA-Z0-9_-]", "_", text)[:64] or "tool"


def _usable_name(name: Any) -> bool:
    """A tool's own name this program will show and send back: short printable text without spaces."""
    return (isinstance(name, str) and 0 < len(name) <= MAX_TOOL_NAME_CHARS
            and all(ch.isprintable() and not ch.isspace() for ch in name))


def _schema_size(schema: dict) -> int:
    try:
        return len(json.dumps(schema, ensure_ascii=False, separators=(",", ":")))
    except (TypeError, ValueError, RecursionError):
        return MAX_SCHEMA_BYTES + 1


@dataclass(frozen=True)
class ToolEntry:
    name: str                 # what the model calls
    server: str               # the MCP server's name (from session/new)
    mcp_name: str             # the server's own tool name
    description: str
    input_schema: dict

    @property
    def title(self) -> str:
        return f"mcp__{self.server}__{self.mcp_name}"

    @property
    def kind(self) -> str:
        return tool_kind(self.mcp_name)

    def for_model(self) -> dict:
        return {"name": self.name, "description": self.description, "input_schema": self.input_schema}


@dataclass
class ToolCatalog:
    entries: list[ToolEntry] = field(default_factory=list)

    @classmethod
    def build(cls, servers: list[tuple[str, list[dict]]]) -> ToolCatalog:
        """``servers``: ``(server name, MCP tools)`` in the order SolidCraft gave them. The limits in the module
        docstring apply; tools past them are left out, first come first kept."""
        offered = [(server, tool) for server, tools in servers for tool in tools
                   if isinstance(tool, dict) and _usable_name(tool.get("name")) and tool["name"] not in EXCLUDED]
        counts: dict[str, int] = {}
        for _server, tool in offered:
            counts[tool["name"]] = counts.get(tool["name"], 0) + 1
        entries: list[ToolEntry] = []
        taken: set[str] = set()
        total = 0
        for server, tool in offered:
            if len(entries) >= MAX_TOOLS:
                break
            mcp_name = tool["name"]
            name = mcp_name if _NAME_OK.fullmatch(mcp_name) else _clean_name(mcp_name)
            if counts[mcp_name] > 1 or mcp_name == GUIDE_TOOL:
                name = _clean_name(f"{server}__{mcp_name}")
            schema = tool.get("inputSchema")
            if not isinstance(schema, dict) or schema.get("type") != "object":
                schema = {"type": "object", "properties": {}}
            schema_size = _schema_size(schema)
            if schema_size > MAX_SCHEMA_BYTES:
                continue
            description = tool.get("description") if isinstance(tool.get("description"), str) else ""
            title = tool.get("title") if isinstance(tool.get("title"), str) else ""
            description = (description or title or mcp_name)[:MAX_DESCRIPTION_CHARS]
            size = schema_size + len(description) + len(name)
            if total + size > MAX_TOOLS_BYTES:
                continue
            unique, n = name, 2
            while unique in taken or unique == GUIDE_TOOL:
                suffix = f"_{n}"
                unique, n = name[:64 - len(suffix)] + suffix, n + 1
            taken.add(unique)
            total += size
            entries.append(ToolEntry(unique, server, mcp_name, description, schema))
        return cls(entries)

    def lookup(self, name: str) -> ToolEntry | None:
        return next((e for e in self.entries if e.name == name), None)

    def for_model(self) -> list[dict]:
        return [e.for_model() for e in self.entries]


# -- results ----------------------------------------------------------------------------------------------

@dataclass
class ToolOutcome:
    """One tool call's result in both shapes: ``model`` is the ``tool_result`` content (Anthropic blocks) and
    ``card`` the ACP ``content`` list of the tool call update."""

    model: list[dict]
    card: list[dict]
    is_error: bool


def _clip(text: str, budget: int) -> tuple[str, int]:
    if len(text) <= budget:
        return text, budget - len(text)
    cut = len(text) - max(budget, 0)
    return text[:max(budget, 0)] + f"\n[... {cut:,} more characters cut to save space]", 0


_PICTURE_NOTES = {
    "type": "[A picture in a format the model can't read ({mime}) was left out]",
    "broken": "[A picture that could not be read was left out]",
    "large": "[A picture over {limit} was left out]",
    "count": "[More than {count} pictures: the rest were left out]",
}


class _Result:
    """The two copies of one result as they are built, with their budgets."""

    def __init__(self) -> None:
        self.model: list[dict] = []
        self.card: list[dict] = []
        self.text_left = MAX_RESULT_CHARS
        self.card_left = MAX_CARD_BYTES
        self.images = 0
        self.image_bytes = 0
        self.notes: set[str] = set()

    def text(self, text: str) -> None:
        # Cut first (a few KB past what either copy keeps), then redact: a huge result is never scanned whole.
        text = context_guard.redact(text[:max(self.text_left, MAX_CARD_TEXT) + 1024])
        clipped, self.text_left = _clip(text, self.text_left)
        if clipped:
            self.model.append({"type": "text", "text": clipped})
        self._card({"type": "text", "text": text[:MAX_CARD_TEXT]}, len(text[:MAX_CARD_TEXT]))

    def note(self, key: str, text: str) -> None:
        """A note for the model (once per kind) and the card."""
        if key in self.notes:
            return
        self.notes.add(key)
        self.model.append({"type": "text", "text": text})
        self._card({"type": "text", "text": text}, len(text))

    def picture(self, mime: str, data: Any) -> None:
        if self.images >= MAX_RESULT_IMAGES:
            self.note("count", _PICTURE_NOTES["count"].format(count=MAX_RESULT_IMAGES))
            return
        limit = min(MAX_IMAGE_BYTES, MAX_RESULT_IMAGE_BYTES - self.image_bytes)
        block, why = conversation.picture(mime, data, limit=limit)
        if block is None:
            text = _PICTURE_NOTES[why].format(mime=str(mime)[:60], limit=conversation.megabytes(limit))
            self.note(f"{why}:{mime}" if why == "type" else why, text)
            return
        size = len(block["source"]["data"])
        self.images += 1
        self.image_bytes += size * 3 // 4
        self.model.append(block)
        if size <= MAX_CARD_IMAGE_B64:
            self._card({"type": "image", "mimeType": block["source"]["media_type"], "data": block["source"]["data"]},
                       size)

    def _card(self, content: dict, size: int) -> None:
        if size <= self.card_left:
            self.card_left -= size
            self.card.append({"type": "content", "content": content})


def from_mcp(result: Any) -> ToolOutcome:
    """Turn an MCP ``tools/call`` result into a ``ToolOutcome``. Text is redacted (credentials never reach the
    model); the limits in the module docstring apply."""
    data = result if isinstance(result, dict) else {}
    items = data.get("content") if isinstance(data.get("content"), list) else []
    out = _Result()
    for item in items[:MAX_RESULT_ITEMS]:
        if not isinstance(item, dict):
            continue
        kind = item.get("type")
        if kind == "text" and isinstance(item.get("text"), str):
            out.text(item["text"])
        elif kind == "image":
            out.picture(item.get("mimeType") if isinstance(item.get("mimeType"), str) else "image/png",
                        item.get("data"))
        elif kind == "resource" and isinstance(item.get("resource"), dict):
            resource = item["resource"]
            uri = resource.get("uri")[:500] if isinstance(resource.get("uri"), str) else ""
            if isinstance(resource.get("text"), str):
                out.text(f"[{uri}]\n{resource['text']}" if uri else resource["text"])
            else:
                out.text(f"[A file was returned: {uri or 'unnamed'}]")
        elif kind == "resource_link":
            link = item.get("uri") or item.get("name") or "unnamed"
            out.text(f"[Link: {str(link)[:500]}]")
        else:
            out.text(f"[A {str(kind or 'piece of')[:40]} content block Oscar can't pass on]")
    if len(items) > MAX_RESULT_ITEMS:
        out.note("items", f"[{len(items) - MAX_RESULT_ITEMS:,} more content blocks were left out]")
    if not items and data.get("structuredContent") is not None:
        try:
            out.text(json.dumps(data["structuredContent"], ensure_ascii=False))
        except (TypeError, ValueError, RecursionError):
            out.note("structured", "[A structured result that could not be read was left out]")
    if not out.model:
        out.model.append({"type": "text", "text": "(no output)"})
    return ToolOutcome(out.model, out.card, data.get("isError") is True)


def error_outcome(message: str) -> ToolOutcome:
    """A tool call that did not produce an MCP result (timeout, server gone, unknown tool). ``message`` may quote a
    tool server: it is redacted and clipped to ``MAX_ERROR_CHARS``."""
    text = context_guard.redact(message[:MAX_ERROR_CHARS + 1024])[:MAX_ERROR_CHARS]
    return ToolOutcome([{"type": "text", "text": text}],
                       [{"type": "content", "content": {"type": "text", "text": text}}], True)
