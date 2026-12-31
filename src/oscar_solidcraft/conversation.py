"""The conversation as the model sees it: Anthropic ``messages``, kept per ACP session.

The history is append-only, because two things depend on earlier turns staying byte-for-byte the same: prompt
caching (a prefix match) and the model's thinking blocks, whose signatures bind the exact prefix before them (the
system prompt, the tool set and every earlier message). Editing any earlier content invalidates every later thinking
block, and the API refuses the request (accounts created from 2026-08-31 on). Removing thinking blocks is allowed:
new ones then bind to the new prefix. So:

* Content is cleaned once, when it enters (credentials redacted, unsupported attachments turned into notes).
* ``cache_control`` is added to COPIES for each request (``with_cache_breakpoints``), never stored.
* The one deliberate edit, dropping old pictures (``prune_images``), happens in steps, and always together with
  ``strip_thinking`` (every thinking block in the history goes). The turn prunes when a new prompt arrives (more than
  ``MAX_IMAGES`` pictures: all but the newest ``KEEP_IMAGES`` go), and inside a turn only as a safety valve (more
  than ``VALVE_IMAGES`` pictures, or a request over ``VALVE_BYTES``). Between prunes the cached prefix holds.
* Appending is always safe: a new prompt joins a trailing user message, the results of a stopped round are added,
  and the newest assistant message may lose a tool call that will never run (it comes after its own thinking).

What enters is checked once, because whatever enters stays: a picture or PDF whose data is not valid base64, or whose
bytes are not the format it claims, would make every later request fail. Such an attachment becomes a short note
(``picture``, ``pdf``). A prompt with more than ``MAX_PROMPT_BLOCKS`` blocks, a picture over ``MAX_IMAGE_BYTES``, a
PDF over ``MAX_PDF_BYTES`` or more than ``MAX_PROMPT_BYTES`` in all is refused (``PromptTooLarge``, 413) before it
joins the history: the gateway would refuse it anyway, after it had cost a request.
"""

from __future__ import annotations

import base64
import binascii
import copy
import os
from typing import Any
from urllib.parse import unquote, urlsplit

from . import context_guard
from .errors import AgentError

MAX_IMAGES = 6                         # at a new prompt: more than this many pictures are pruned
KEEP_IMAGES = 3                        # the newest pictures a prune keeps
VALVE_IMAGES = 12                      # inside a turn: prune only past this many pictures ...
VALVE_BYTES = 24 * 1024 * 1024         # ... or when the request would be larger than this (the gateway takes 32 MB)
PRUNED_IMAGE_NOTE = "[An earlier picture, removed to save space]"
THINKING_TYPES = frozenset({"thinking", "redacted_thinking"})
NO_REPLY_NOTE = "(no reply)"
MAX_BREAKPOINTS = 4
CACHE = {"type": "ephemeral"}
MODEL_IMAGE_TYPES = frozenset({"image/png", "image/jpeg", "image/gif", "image/webp"})
MAX_PROMPT_BLOCKS = 100                # SolidCraft sends one text block, the view picture and the user's files
MAX_IMAGE_BYTES = 10 * 1024 * 1024     # one picture, decoded (a SolidCraft screenshot is a few hundred KB)
MAX_PDF_BYTES = 16 * 1024 * 1024       # one PDF, decoded (base64 makes it 21 MB in the request)
MAX_PROMPT_BYTES = VALVE_BYTES         # one prompt, as sent
MAX_NAME_CHARS = 300                   # a file name or link shown to the model


class PromptTooLarge(AgentError):
    """A prompt this program will not send (413, shown to the user as is)."""

    def __init__(self, message: str):
        super().__init__(413, message)


def megabytes(size: int) -> str:
    return f"{size / (1024 * 1024):.1f} MB"


def decode_base64(data: str) -> tuple[str, bytes] | None:
    """``(clean base64, bytes)`` of ``data``, or None when it is not base64. Line breaks (some encoders wrap at 76
    characters) are removed, since the API refuses them."""
    for text in (data, "".join(data.split())):
        try:
            return text, base64.b64decode(text, validate=True)
        except (binascii.Error, ValueError):
            continue
    return None


def sniff_image(raw: bytes) -> str | None:
    """The media type the bytes of a picture really have (PNG, JPEG, GIF, WebP), else None."""
    if raw.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if raw.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if raw[:6] in (b"GIF87a", b"GIF89a"):
        return "image/gif"
    if raw[:4] == b"RIFF" and raw[8:12] == b"WEBP":
        return "image/webp"
    return None


def picture(mime: Any, data: Any, *, limit: int | None = None) -> tuple[dict | None, str]:
    """``(image block, "")`` for a picture the model can read, else ``(None, why)``: ``"type"`` (a format it can't
    read, or bytes that are not the format claimed), ``"broken"`` (not base64) or ``"large"`` (over ``limit``,
    default ``MAX_IMAGE_BYTES``)."""
    limit = MAX_IMAGE_BYTES if limit is None else limit
    if not isinstance(data, str) or not data:
        return None, "broken"
    if mime not in MODEL_IMAGE_TYPES:
        return None, "type"
    if len(data) * 3 // 4 > limit + 3:
        return None, "large"
    decoded = decode_base64(data)
    if decoded is None:
        return None, "broken"
    clean, raw = decoded
    if len(raw) > limit:
        return None, "large"
    actual = sniff_image(raw[:16])
    if actual is None:
        return None, "type"
    return {"type": "image", "source": {"type": "base64", "media_type": actual, "data": clean}}, ""


def pdf(data: Any, *, limit: int | None = None) -> tuple[dict | None, str]:
    """``(document block, "")`` for a PDF, else ``(None, why)`` as for ``picture`` (default limit ``MAX_PDF_BYTES``)."""
    limit = MAX_PDF_BYTES if limit is None else limit
    if not isinstance(data, str) or not data:
        return None, "broken"
    if len(data) * 3 // 4 > limit + 3:
        return None, "large"
    decoded = decode_base64(data)
    if decoded is None or b"%PDF-" not in decoded[1][:1024]:   # readers allow a little junk before the header
        return None, "broken"
    clean, raw = decoded
    if len(raw) > limit:
        return None, "large"
    return {"type": "document", "source": {"type": "base64", "media_type": "application/pdf", "data": clean}}, ""


def _clip(text: Any, limit: int = MAX_NAME_CHARS) -> str:
    value = text if isinstance(text, str) else ""
    return value if len(value) <= limit else value[:limit] + "…"


def file_name(uri: str) -> str:
    try:
        return os.path.basename(unquote(urlsplit(uri).path)) or uri
    except ValueError:
        return uri


def _block_size(block: dict) -> int:
    source = block.get("source")
    if isinstance(source, dict):
        return len(source.get("data") or "")
    return len(block.get("text") or "")


def user_content(prompt: Any) -> list[dict]:
    """Anthropic content blocks for an ACP ``session/prompt`` ``prompt`` array (see the SolidCraft contract:
    one text block, then pictures, then PDFs as embedded resources). Raises ``PromptTooLarge`` (module docstring)."""
    items = prompt if isinstance(prompt, list) else []
    if len(items) > MAX_PROMPT_BLOCKS:
        raise PromptTooLarge(f"This message has too many parts ({len(items)}; the limit is {MAX_PROMPT_BLOCKS}). "
                             "Attach fewer files.")
    blocks: list[dict] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        kind = item.get("type")
        if kind == "text":
            text = item.get("text")
            if isinstance(text, str) and text.strip():
                blocks.append({"type": "text", "text": context_guard.redact(text)})
        elif kind == "image":
            mime = item.get("mimeType") if isinstance(item.get("mimeType"), str) else ""
            block, why = picture(mime, item.get("data"))
            if why == "large":
                size = megabytes(len(item["data"]) * 3 // 4)
                raise PromptTooLarge(f"A picture in this message is too large to send ({size}; the limit is "
                                     f"{megabytes(MAX_IMAGE_BYTES)}). Attach a smaller one.")
            blocks.append(block or {"type": "text", "text": f"[A picture the model can't read ({_clip(mime, 60)}) "
                                                            "was left out]"})
        elif kind == "resource" and isinstance(item.get("resource"), dict):
            resource = item["resource"]
            uri = _clip(resource.get("uri"))
            mime = resource.get("mimeType")
            if isinstance(resource.get("blob"), str) and mime == "application/pdf":
                document, why = pdf(resource["blob"])
                if why == "large":
                    size = megabytes(len(resource["blob"]) * 3 // 4)
                    raise PromptTooLarge(f"A PDF in this message is too large to send ({size}; the limit is "
                                         f"{megabytes(MAX_PDF_BYTES)}). Attach a smaller one.")
                if document is None:
                    blocks.append({"type": "text", "text": f"[Attached file {file_name(uri) or 'unnamed'} was left out: "
                                                           "it is not a readable PDF]"})
                    continue
                if uri:
                    document["title"] = file_name(uri)[:200]
                blocks.append(document)
            elif isinstance(resource.get("text"), str):
                header = f"[Attached file: {uri}]\n" if uri else ""
                blocks.append({"type": "text", "text": header + context_guard.redact(resource["text"])})
            else:
                kind_name = _clip(mime, 60) if isinstance(mime, str) and mime else "unknown type"
                blocks.append({"type": "text", "text": f"[Attached file {file_name(uri) or 'unnamed'} "
                                                       f"({kind_name}) was left out: Oscar can't read it]"})
        elif kind == "resource_link":
            blocks.append({"type": "text", "text": f"[Attached: {_clip(item.get('name'))} {_clip(item.get('uri'))}]"})
        elif kind == "audio":
            blocks.append({"type": "text", "text": "[An audio clip was attached; Oscar can't listen to audio.]"})
        else:
            blocks.append({"type": "text", "text": f"[An attachment of type {str(kind)[:40]} was left out]"})
    total = sum(_block_size(b) for b in blocks)
    if total > MAX_PROMPT_BYTES:
        raise PromptTooLarge(f"This message is too large to send ({megabytes(total)}; the limit is "
                             f"{megabytes(MAX_PROMPT_BYTES)}). Attach fewer or smaller files.")
    return blocks


def append_user(messages: list[dict], blocks: list[dict]) -> None:
    """Add the user's new content. When the history already ends with a user message (a turn that was stopped or
    failed before the model answered), the new blocks join it: the API wants the roles to alternate."""
    if not blocks:
        blocks = [{"type": "text", "text": "(empty message)"}]
    if messages and messages[-1].get("role") == "user":
        messages[-1]["content"] = list(messages[-1]["content"]) + blocks
    else:
        messages.append({"role": "user", "content": list(blocks)})


def unanswered_tool_uses(messages: list[dict]) -> list[dict]:
    """The ``tool_use`` blocks of a trailing assistant message (they need ``tool_result``s before anything else)."""
    if not messages or messages[-1].get("role") != "assistant":
        return []
    return [b for b in messages[-1].get("content") or [] if isinstance(b, dict) and b.get("type") == "tool_use"]


# -- pictures -----------------------------------------------------------------------------------------------

def _image_slots(messages: list[dict]) -> list[tuple[list, int]]:
    """Every picture in user messages and tool results, oldest first, as ``(containing list, index)``."""
    slots: list[tuple[list, int]] = []
    for message in messages:
        if message.get("role") != "user" or not isinstance(message.get("content"), list):
            continue
        content = message["content"]
        for i, block in enumerate(content):
            if not isinstance(block, dict):
                continue
            if block.get("type") == "image":
                slots.append((content, i))
            elif block.get("type") == "tool_result" and isinstance(block.get("content"), list):
                inner = block["content"]
                slots += [(inner, j) for j, b in enumerate(inner) if isinstance(b, dict) and b.get("type") == "image"]
    return slots


def count_images(messages: list[dict]) -> int:
    return len(_image_slots(messages))


def prune_images(messages: list[dict], limit: int = MAX_IMAGES) -> int:
    """When more than ``limit`` pictures are in the history, replace all but the newest ``KEEP_IMAGES`` with a short
    note and strip every thinking block (the edit would invalidate them), in place. Returns how many pictures were
    replaced (0: nothing changed)."""
    slots = _image_slots(messages)
    if len(slots) <= limit or len(slots) <= KEEP_IMAGES:
        return 0
    old = slots[:-KEEP_IMAGES]
    for container, index in old:
        container[index] = {"type": "text", "text": PRUNED_IMAGE_NOTE}
    strip_thinking(messages)
    return len(old)


def strip_thinking(messages: list[dict]) -> int:
    """Remove every ``thinking`` and ``redacted_thinking`` block from the history, in place (text and tool calls stay,
    so roles still alternate and every tool call keeps its result). An assistant message left empty gets a short
    note. Returns how many blocks were removed."""
    removed = 0
    for message in messages:
        content = message.get("content")
        if message.get("role") != "assistant" or not isinstance(content, list):
            continue
        kept = [b for b in content if not (isinstance(b, dict) and b.get("type") in THINKING_TYPES)]
        if len(kept) != len(content):
            removed += len(content) - len(kept)
            message["content"] = kept or [{"type": "text", "text": NO_REPLY_NOTE}]
    return removed


# -- caching ------------------------------------------------------------------------------------------------

def with_cache_breakpoints(system: list[dict], tools: list[dict], messages: list[dict]
                           ) -> tuple[list[dict], list[dict], list[dict]]:
    """Copies of the three parts with ``cache_control`` on the last system block, the last tool, the last block of
    the newest user message and (while the total stays within ``MAX_BREAKPOINTS``) the previous user message. The
    server adds none of its own, so the request never exceeds the API's four."""
    system = [dict(b) for b in system]
    tools = [dict(t) for t in tools]
    messages = copy.deepcopy(messages)
    used = 0
    if system:
        system[-1]["cache_control"] = dict(CACHE)
        used += 1
    if tools:
        tools[-1]["cache_control"] = dict(CACHE)
        used += 1
    marked = 0
    for message in reversed(messages):
        if used >= MAX_BREAKPOINTS or marked >= 2:
            break
        content = message.get("content")
        if message.get("role") != "user" or not isinstance(content, list) or not content:
            continue
        last = content[-1]
        if isinstance(last, dict) and last.get("type") in ("text", "image", "document", "tool_result"):
            last["cache_control"] = dict(CACHE)
            used += 1
            marked += 1
    return system, tools, messages


def count_breakpoints(value: Any) -> int:
    """How many ``cache_control`` markers a request body holds (the tests check the limit with it)."""
    if isinstance(value, dict):
        return ("cache_control" in value) + sum(count_breakpoints(v) for v in value.values())
    if isinstance(value, list):
        return sum(count_breakpoints(v) for v in value)
    return 0
