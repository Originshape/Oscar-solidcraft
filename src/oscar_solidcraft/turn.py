"""One ``session/prompt``: the model-and-tools loop.

The loop is generic on purpose. Oscar's SolidCraft prompt and its guides live on the OriginShape server, which adds
them to every request made with this program's sign-in (ADR 0013). What this program sends as ``system`` is what
SolidCraft and its tools say about themselves, the assistant doctrine (``doctrine``: the process rules this program
can guarantee — discovery before execution, honest capabilities, validation before claims), and a line of context.

Old pictures are pruned when the prompt arrives, before it joins the history (``conversation`` explains why that
also strips the thinking blocks). Each round then sends the conversation, streams text and thinking summaries to
SolidCraft, keeps the assistant message as received, and runs its tool calls one after another, in order, through
SolidCraft's MCP server, showing a card for each. ``oscar_guide`` calls are the server's: they get a placeholder result
here and the server puts the guide in before the model sees it. Within a turn the history only grows; pictures are
pruned there only as a safety valve. ``system`` and ``tools`` stay byte-identical for the whole session.

If the API refuses a round because a thinking block no longer matches the conversation (an earlier edit, or a server
deploy that changed Oscar's prompt), the thinking blocks are stripped and the round is sent once more.

Ends: the model's stop reason (``end_turn``, ``max_tokens``, ``refusal``), ``cancelled`` when SolidCraft sends
``session/cancel`` (the task is cancelled; an MCP call in flight is cancelled with it), ``max_turn_requests`` after
``MAX_ROUNDS`` model calls. Errors are ``AgentError``s for SolidCraft to show. Whatever happens, the history is left
valid for the next prompt: every tool call gets a result.

Guards that keep a runaway prompt (a confused model, or text in a tool result steering it) from spending the user's
credits, besides ``MAX_ROUNDS``. Each ends the turn with ``max_turn_requests`` and a line in the chat saying why; the
tool calls not run get a "not run" result, so the next message can carry on:

* A loop: the same tool with the same input ``LOOP_LIMIT`` times in one prompt, with no successful edit of the design
  in between (looking again after a change is normal, asking the same thing of an unchanged design is not). The call
  that would be the ``LOOP_LIMIT``-th is not run.
* ``MAX_PROMPT_OUTPUT_TOKENS`` output tokens in one prompt, from each round's ``usage``.
* Retries share one ``gateway.RetryBudget`` per prompt.

What a tool returns reaches the model only as a ``tool_result``; nothing a tool or the model says becomes ``system``
text, a sign-out, a server change or a file this program writes.

When the user shares their chats (``sharing``: asked here, before the first message is answered), the turn keeps a
``Transcript`` of what it did and hands it to the agent's ``records.Recorder`` once it has ended, however it ended. A
problem with the copy never reaches the chat.
"""

from __future__ import annotations

import asyncio
import datetime
import hashlib
import json
import platform
from typing import TYPE_CHECKING, Any

from . import __version__, conversation, gateway, identity, logs, records, sharing, tools
from .doctrine import doctrine_text
from .auth import account
from .auth.account import AccountSnapshot
from .auth.transport import AuthError, AuthUnavailable, SignedOut
from .errors import AgentError, SignInRequired
from .jsonrpc import ConnectionClosed, RemoteError
from .threads import in_thread
from .transcript import Step, Transcript, title_of

if TYPE_CHECKING:   # pragma: no cover
    from .acp import Agent, Session

MAX_ROUNDS = 60
MAX_OUTPUT_TOKENS = 32000
LOOP_LIMIT = 3
MAX_PROMPT_OUTPUT_TOKENS = 200_000
STOPPED_NOTE = "Not run: the user stopped the message."
LOOP_NOTE = ("Not run: this exact call (same tool, same input) was already made twice in this message without the "
             "design changing, so Oscar stopped to avoid a loop.")
BUDGET_NOTE = "Not run: this message reached Oscar's limit of model output for one message."
AFTER_STOP_NOTE = "Not run: Oscar stopped this message at an earlier call."
_ORDINALS = {2: "second", 3: "third", 4: "fourth", 5: "fifth"}
STOP_REASONS = {"end_turn": "end_turn", "stop_sequence": "end_turn", "max_tokens": "max_tokens",
                "model_context_window_exceeded": "max_tokens", "refusal": "refusal"}
# What a copy of the chat says about an ending SolidCraft shows in its own words.
ENDINGS = {"max_tokens": "(The answer reached its length limit.)", "refusal": "(The model declined to answer.)"}


def _os_name() -> str:
    name = platform.system()
    return {"Darwin": "macOS"}.get(name, name or "an unknown OS")


def context_line(client_info: dict) -> str:
    host = client_info.get("title") or client_info.get("name") or identity.HOST_APP
    version = client_info.get("version") or "(version unknown)"
    today = datetime.date.today().isoformat()
    return (f"Context: {host} {version}, through {identity.APP_TITLE} {__version__}, on {_os_name()}. "
            f"This chat started on {today}.")


def system_blocks(session: Session, client_info: dict) -> list[dict]:
    """SolidCraft's note for agents, each MCP server's own instructions, the assistant doctrine, then the context
    line. The context line is fixed when the session's first turn starts: ``system`` must not change under the
    conversation (not even at midnight), or every thinking block in it stops matching; the doctrine is read once
    per process for the same reason."""
    if not session.context:
        session.context = context_line(client_info)
    blocks: list[dict] = []
    if session.system_append:
        blocks.append({"type": "text", "text": session.system_append})
    for server in session.servers:
        if server.instructions:
            blocks.append({"type": "text", "text": f"Instructions from the MCP server \"{server.name}\":\n"
                                                   f"{server.instructions}"})
    doctrine = doctrine_text()
    if doctrine:
        blocks.append({"type": "text", "text": doctrine})
    blocks.append({"type": "text", "text": session.context})
    return blocks


def call_key(name: str, arguments: Any) -> str:
    """What makes two tool calls "the same" for the loop guard: the tool and its input, key order ignored."""
    try:
        text = json.dumps(arguments, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    except (TypeError, ValueError, RecursionError):
        text = repr(type(arguments))
    return hashlib.sha256(f"{name}\0{text}".encode("utf-8", "replace")).hexdigest()


def output_tokens(usage: Any) -> int:
    value = usage.get("output_tokens") if isinstance(usage, dict) else None
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        return 0
    return min(value, 10_000_000)


def max_tokens_for(model: str) -> int:
    info = account.cached_model(model)
    limit = info.max_output_tokens if info is not None and info.max_output_tokens else MAX_OUTPUT_TOKENS
    return min(limit, MAX_OUTPUT_TOKENS)


class Turn:
    """One prompt in one session. ``run()`` returns the ACP stop reason."""

    def __init__(self, agent: Agent, session: Session, prompt: Any):
        self.agent = agent
        self.session = session
        self.prompt = prompt
        self._pending_tools: list[dict] = []   # this round's tool calls
        self._results: dict[str, dict] = {}    # tool_use id -> its tool_result block
        self._calls: dict[str, int] = {}       # call_key -> times run since the design last changed
        self._output_tokens = 0
        self._retries = gateway.RetryBudget(gateway.PROMPT_RETRIES)
        self._stop_note = ""                   # set by a guard: the turn ends after this round
        self._transcript: Transcript | None = None   # only when the user shares their chats
        self._account: AccountSnapshot | None = None
        self._number = session.turns           # this message's place in the chat
        session.turns += 1

    async def run(self) -> str:
        history = self.session.history
        stop, problem = "", ""
        try:
            stop = await self._run()
        except asyncio.CancelledError:
            stop = "cancelled"
            self._settle_tools(STOPPED_NOTE)
            logs.log_event("turn", event="cancelled", session=self.session.id)
            return stop
        except BaseException as e:
            problem = e.message if isinstance(e, AgentError) else "Oscar hit an internal error."
            self._settle_tools("Not run: the message ended with an error.")
            raise
        finally:
            self._record(stop, problem)
            self.agent.status_soon(force=True)
        logs.log_event("turn", event="end", session=self.session.id, stop=stop, messages=len(history))
        return stop

    def _settle_tools(self, note: str) -> None:
        """Give every tool call of an interrupted round its result, so the next request is valid."""
        pending = conversation.unanswered_tool_uses(self.session.history)
        if not pending:
            return
        content = [self._results.get(block.get("id")) or
                   {"type": "tool_result", "tool_use_id": block.get("id"), "is_error": True,
                    "content": [{"type": "text", "text": note}]} for block in pending]
        self.session.history.append({"role": "user", "content": content})

    # -- the copy OriginShape keeps ---------------------------------------------------------------------------

    async def _start_transcript(self) -> None:
        """Keep a transcript when the user shares their chats, asking them first when they have not answered yet."""
        snapshot = self._account
        if snapshot is None or not snapshot.records_allowed:
            return
        try:
            server = self.agent.auth().api_url
            shared = await in_thread(sharing.choice, server, snapshot.email)
            if shared is None and not self.session.share_asked and await in_thread(
                    sharing.may_ask, server, snapshot.email):
                self.session.share_asked = True
                shared = await sharing.ask(self.agent, self.session.id, server, snapshot.email)
            if shared:
                self._transcript = Transcript.of(self.prompt)
        except Exception as e:  # noqa: BLE001 - the message is answered whatever happens to its copy
            logs.log_event("records", level="warning", event="not_started", error=type(e).__name__)

    def _record(self, stop: str, problem: str) -> None:
        """Hand the finished turn to the recorder. Never raises."""
        transcript, snapshot, session = self._transcript, self._account, self.session
        if transcript is None or snapshot is None:
            return
        try:
            transcript.note(problem or ENDINGS.get(stop, ""))
            session.title = session.title or title_of(transcript.prompt)
            session.design = transcript.design = transcript.design or session.design
            self.agent.recorder.submit(records.TurnRecord(
                chat_id=session.id, turn=self._number, transcript=transcript, title=session.title, model=session.model,
                client=gateway.client_header(self.agent.client_version), ok=stop == "end_turn",
                stopped=stop == "cancelled", files=transcript.files()),
                api_url=self.agent.auth().api_url, email=snapshot.email)
        except Exception as e:  # noqa: BLE001
            logs.log_event("records", level="warning", event="not_recorded", error=type(e).__name__)

    async def _say(self, text: str) -> None:
        """A line of Oscar's own in the chat."""
        if self._transcript is not None:
            self._transcript.note(text)
        await self.agent.message_chunk(self.session.id, text)

    async def _streamed(self, text: str) -> None:
        if self._transcript is not None:
            self._transcript.stream(text)
        await self.agent.message_chunk(self.session.id, text)

    def _step(self, block: dict) -> Step | None:
        """The transcript's entry for a tool call, shown as unfinished until ``Transcript.finish``."""
        if self._transcript is None:
            return None
        name = str(block.get("name") or "")
        entry = self.session.catalog.lookup(name)
        return self._transcript.step(entry.mcp_name if entry is not None else name,
                                     block.get("input") if isinstance(block.get("input"), dict) else {})

    # -- the loop ---------------------------------------------------------------------------------------------

    async def _check_account(self) -> AccountSnapshot | None:
        """The version gate (``/v1/me`` ``client.min_version``); a signed-out account is told to sign in. Returns the
        account, or None for network trouble, which is left for the model request to report."""
        try:
            snapshot = await in_thread(self.agent.auth().account)
        except SignedOut as e:
            if e.code == "suspended":
                raise AgentError(403, str(e)) from None
            raise SignInRequired(gateway.SIGNED_OUT_MESSAGE) from None
        except (AuthUnavailable, AuthError):
            return None
        message = account.outdated_message(snapshot)
        if message:
            raise AgentError(426, message)
        return snapshot

    async def _run(self) -> str:
        session, history = self.session, self.session.history
        self._account = await self._check_account()
        await self._start_transcript()
        blocks = conversation.user_content(self.prompt)
        if session.startup_problems and not session.told_problems:
            session.told_problems = True
            note = ("SolidCraft's tools could not be started (" + "; ".join(session.startup_problems)
                    + "), so Oscar can only answer in words this time. Press Connect again to retry.")
            await self._say(note + "\n\n")
            blocks.insert(0, {"type": "text", "text": f"[Note from {identity.APP_TITLE}: {note}]"})
        pruned = conversation.prune_images(history)   # at the user-turn boundary, before the new prompt joins
        if pruned:
            logs.log_event("turn", event="pruned", session=session.id, pictures=pruned, at="prompt")
        conversation.append_user(history, blocks)
        for round_number in range(1, MAX_ROUNDS + 1):
            message = await self._round()
            content = message.content
            if self._transcript is not None:
                self._transcript.said(content)
            if not any(b.get("type") not in conversation.THINKING_TYPES for b in content):
                # Never end an assistant message with thinking (or leave it empty); appending after the thinking
                # keeps its signature valid.
                content = content + [{"type": "text", "text": conversation.NO_REPLY_NOTE}]
            history.append({"role": "assistant", "content": content})
            logs.log_event("turn", event="round", session=session.id, round=round_number, stop=message.stop_reason,
                           usage=message.usage)
            self._output_tokens += output_tokens(message.usage)
            uses = [b for b in content if b.get("type") == "tool_use"]
            if message.stop_reason not in ("tool_use", "pause_turn") or (message.stop_reason == "tool_use"
                                                                         and not uses):
                if uses:   # a reply that ended with calls it does not wait for: answer them, or the next request fails
                    self._decline(uses, "Not run: the reply ended before its tool calls could run.")
                return STOP_REASONS.get(message.stop_reason, "end_turn")
            if self._output_tokens >= MAX_PROMPT_OUTPUT_TOKENS:
                self._stop_note = (f"Oscar stopped here: this message has used {self._output_tokens:,} output tokens "
                                   f"of the model, its limit for one message. Send another message to go on.")
                if uses:
                    self._decline(uses, BUDGET_NOTE)
            elif uses:
                await self._run_tools(uses, message.bad_inputs)
            if self._stop_note:
                logs.log_event("turn", level="warning", event="guard", session=session.id, round=round_number,
                               output_tokens=self._output_tokens)
                await self._say("\n\n" + self._stop_note + "\n")
                return "max_turn_requests"
        return "max_turn_requests"

    def _request(self) -> bytes:
        session = self.session
        system, tool_list, messages = conversation.with_cache_breakpoints(
            system_blocks(session, self.agent.client_info), session.catalog.for_model(), session.history)
        return gateway.encode_body(gateway.request_body(session.model, max_tokens_for(session.model), system,
                                                        tool_list, messages))

    async def _round(self) -> gateway.AssistantMessage:
        """One model call. Prunes pictures only as a safety valve (too many, or a request too large); strips the
        thinking blocks and tries once more when the API says they no longer match the conversation."""
        session, history = self.session, self.session.history
        if conversation.prune_images(history, limit=conversation.VALVE_IMAGES):
            logs.log_event("turn", event="pruned", session=session.id, at="valve_pictures")
        data = self._request()
        if len(data) > conversation.VALVE_BYTES and conversation.prune_images(history, limit=0):
            logs.log_event("turn", event="pruned", session=session.id, at="valve_size", bytes=len(data))
            data = self._request()
        headers = gateway.request_headers(session.id, self.agent.client_version)
        retried = False
        while True:
            try:
                return await gateway.complete(
                    self.agent.auth(), data, headers,
                    on_text=self._streamed,
                    on_thinking=lambda text: self.agent.thought_chunk(session.id, text), budget=self._retries)
            except gateway.ThinkingRejected:
                if retried or not conversation.strip_thinking(history):
                    raise
                retried = True
                logs.log_event("turn", level="warning", event="thinking_rejected", session=session.id)
                data = self._request()

    async def _run_tools(self, uses: list[dict], bad_inputs: set[str]) -> None:
        """Run this round's calls in order. The loop guard may stop before one: it and the rest are not run."""
        self._results = {}
        for block in uses:
            name = str(block.get("name") or "")
            raw_input = block.get("input") if isinstance(block.get("input"), dict) else {}
            key = call_key(name, raw_input)
            if self._calls.get(key, 0) + 1 >= LOOP_LIMIT:
                self._stop_note = (f"Oscar stopped here: it was about to run {name[:64]!r} with the same input for "
                                   f"the {_ORDINALS.get(LOOP_LIMIT, f'{LOOP_LIMIT}th')} time, without the design "
                                   "changing in between. Send another message to go on.")
                self._results[block["id"]] = self._not_run(block, LOOP_NOTE)
                break
            result = await self._run_tool(block, bad=block["id"] in bad_inputs)
            self._results[block["id"]] = result
            self._count(key, name, result)
        for block in uses:
            if block["id"] not in self._results:
                self._results[block["id"]] = self._not_run(block, AFTER_STOP_NOTE)
        self.session.history.append({"role": "user", "content": [self._results[b["id"]] for b in uses]})
        self._results = {}

    def _count(self, key: str, name: str, result: dict) -> None:
        """Count a call that ran. A successful edit changes the design, so every count starts again."""
        entry = self.session.catalog.lookup(name)
        if entry is not None and entry.kind == "edit" and not result.get("is_error"):
            self._calls = {}
        else:
            self._calls[key] = self._calls.get(key, 0) + 1

    def _not_run(self, block: dict, note: str) -> dict:
        step = self._step(block)
        if step is not None:
            step.detail = note
        return {"type": "tool_result", "tool_use_id": block.get("id"), "is_error": True,
                "content": [{"type": "text", "text": note}]}

    def _decline(self, uses: list[dict], note: str) -> None:
        """Give every call of this round a "not run" result (a guard ended the turn before they ran)."""
        self.session.history.append({"role": "user", "content": [self._not_run(b, note) for b in uses]})

    @staticmethod
    def _tool_result(tool_use_id: str, outcome: tools.ToolOutcome) -> dict:
        result: dict = {"type": "tool_result", "tool_use_id": tool_use_id, "content": outcome.model}
        if outcome.is_error:
            result["is_error"] = True
        return result

    async def _run_tool(self, block: dict, *, bad: bool) -> dict:
        call_id, name = str(block.get("id")), str(block.get("name") or "")
        raw_input = block.get("input") if isinstance(block.get("input"), dict) else {}
        sid = self.session.id
        step = self._step(block)
        if name == tools.GUIDE_TOOL:
            if step is not None:
                step.ok, step.detail = True, ""
            guide = "".join(ch for ch in str(raw_input.get("name") or "")[:100] if ch.isprintable())
            await self.agent.update(sid, {"sessionUpdate": "tool_call", "toolCallId": call_id,
                                          "title": f"{tools.GUIDE_TOOL}: {guide}", "kind": "read",
                                          "status": "completed", "rawInput": raw_input})
            return {"type": "tool_result", "tool_use_id": call_id,
                    "content": [{"type": "text", "text": tools.GUIDE_PLACEHOLDER}]}
        entry = self.session.catalog.lookup(name)
        title = entry.title if entry is not None else name
        kind = entry.kind if entry is not None else "other"
        await self.agent.update(sid, {"sessionUpdate": "tool_call", "toolCallId": call_id, "title": title,
                                      "kind": kind, "status": "pending", "rawInput": raw_input})
        raw = None
        if bad:
            outcome = tools.error_outcome("The tool input was not a valid JSON object, so the call was not run.")
        elif entry is None:
            outcome = tools.error_outcome(f"There is no tool named {name!r}.")
        else:
            await self.agent.update(sid, {"sessionUpdate": "tool_call_update", "toolCallId": call_id,
                                          "status": "in_progress"})
            outcome, raw = await self._call(entry, raw_input, call_id)
        if self._transcript is not None and step is not None:
            self._transcript.finish(step, outcome, raw)
        await self.agent.update(sid, {"sessionUpdate": "tool_call_update", "toolCallId": call_id,
                                      "status": "failed" if outcome.is_error else "completed",
                                      "content": outcome.card})
        return self._tool_result(call_id, outcome)

    async def _call(self, entry: tools.ToolEntry, arguments: dict, call_id: str) -> tuple[tools.ToolOutcome, Any]:
        """The call's outcome, and SolidCraft's answer as it came (None when it gave none)."""
        server = self.session.server(entry.server)
        if server is None or not server.alive:
            return tools.error_outcome(f"SolidCraft's tool server ({entry.server}) is not running. Press Connect "
                                       "again in the Assistant panel to restart it."), None
        try:
            result = await server.call_tool(entry.mcp_name, arguments)
        except asyncio.CancelledError:
            await self.agent.update(self.session.id, {"sessionUpdate": "tool_call_update", "toolCallId": call_id,
                                                      "status": "failed", "content": tools.error_outcome(
                                                          "Stopped by the user.").card})
            raise
        except asyncio.TimeoutError:
            return tools.error_outcome("SolidCraft did not answer within 6 minutes. The step may still be running: "
                                       "ask `running` or `pending` before sending it again."), None
        except RemoteError as e:
            return tools.error_outcome(f"SolidCraft refused the call: {e.message}"), None
        except ConnectionClosed:
            return tools.error_outcome(f"SolidCraft's tool server ({entry.server}) stopped. Press Connect again in "
                                       "the Assistant panel to restart it."), None
        return tools.from_mcp(result), result
