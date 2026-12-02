"""turn: stop reasons and the round limit, in process (an Agent on a capturing transport, the fake gateway), and the
history staying valid for the next request after each kind of ending (the fake gateway refuses invalid ones). Also the
guards against a runaway prompt: the loop guard, the output budget and the retry budget shared by every round."""

import asyncio
import itertools
import json
import os
import unittest
from unittest import mock

from oscar_solidcraft import conversation, gateway, logs, turn
from oscar_solidcraft.acp import Agent, Session
from oscar_solidcraft.auth import account, discovery, keystore, session
from oscar_solidcraft.auth.account import ModelInfo
from oscar_solidcraft.auth.transport import TokenSet
from oscar_solidcraft.errors import AgentError
from oscar_solidcraft.tools import ToolCatalog
from support.fake_mcp import PNG_2X2
from support.fake_originshape import FakeOriginShape, gateway_error, sse_message, text, thinking, tool_use


class DesignServer:
    """Stands in for SolidCraft's MCP server with a read tool and an edit tool; ``batch`` fails when told to."""

    name = "solidcraft-app"
    instructions = "stub"
    alive = True
    tools = [{"name": "measure", "description": "Measure", "inputSchema": {"type": "object"}},
             {"name": "batch", "description": "Edit", "inputSchema": {"type": "object"}}]

    def __init__(self):
        self.calls: list[tuple[str, dict]] = []

    async def call_tool(self, name, arguments, timeout=None):
        self.calls.append((name, arguments))
        failed = name == "batch" and arguments.get("fail")
        return {"content": [{"type": "text", "text": "refused" if failed else f"ok {len(self.calls)}"}],
                "isError": bool(failed)}

    async def close(self):
        pass


class ScreenshotServer:
    """Stands in for SolidCraft's MCP server: every call returns a picture."""

    name = "solidcraft-app"
    instructions = "stub"
    alive = True
    tools = [{"name": "screenshot", "description": "Look", "inputSchema": {"type": "object"}}]

    async def call_tool(self, name, arguments, timeout=None):
        return {"content": [{"type": "image", "data": PNG_2X2, "mimeType": "image/png"}]}

    async def close(self):
        pass


def images_in(body: dict) -> int:
    return conversation.count_images(body["messages"])


def thinking_in(body: dict) -> int:
    return sum(1 for m in body["messages"] if isinstance(m.get("content"), list)
               for b in m["content"] if b.get("type") in conversation.THINKING_TYPES)


class CaptureTransport:
    def __init__(self):
        self.sent: list[dict] = []

    async def read_line(self):
        return None

    async def write_line(self, data: bytes) -> None:
        self.sent.append(json.loads(data))

    async def close(self) -> None:
        pass


class TurnTest(unittest.TestCase):
    def setUp(self):
        for reset in (discovery.clear_cache, session.reset_sessions, keystore.reset_memory, account.clear_model_cache):
            reset()
            self.addCleanup(reset)
        self.fake = FakeOriginShape()
        self.addCleanup(self.fake.close)
        patcher = mock.patch.dict(os.environ, {"OSCAR_API_URL": self.fake.url})
        patcher.start()
        self.addCleanup(patcher.stop)
        data = self.fake.issue_tokens()
        session.get_session(self.fake.url).complete_sign_in(TokenSet(data["access_token"], data["refresh_token"]))
        self.transport = CaptureTransport()
        self.agent = Agent(self.transport)
        self.agent.client_info = {"name": "solidcraft", "title": "SolidCraft", "version": "0.26.0"}
        self.session = Session(id="sess-1", cwd="/tmp", model="origin1", models=[ModelInfo("origin1", "Origin1")])
        self._shots = itertools.count()

    def use_screenshots(self) -> None:
        server = ScreenshotServer()
        self.session.servers = [server]
        self.session.catalog = ToolCatalog.build([(server.name, server.tools)])

    def shot_round(self) -> object:
        """A look from a new angle each time (the same look twice in a row would be a loop)."""
        return sse_message([thinking("look again"), tool_use("screenshot", {"angle": next(self._shots)})])

    def use_design(self) -> DesignServer:
        server = DesignServer()
        self.session.servers = [server]
        self.session.catalog = ToolCatalog.build([(server.name, server.tools)])
        return server

    def said(self) -> str:
        return "".join(m["params"]["update"]["content"]["text"] for m in self.transport.sent
                       if m.get("method") == "session/update"
                       and m["params"]["update"]["sessionUpdate"] == "agent_message_chunk")

    def prompt(self, words: str = "make a box") -> str:
        async def scenario():
            stop = await turn.Turn(self.agent, self.session, [{"type": "text", "text": words}]).run()
            await asyncio.sleep(0.05)   # let the status refresh finish
            return stop

        return asyncio.run(asyncio.wait_for(scenario(), 20))

    def test_stop_reasons(self):
        cases = [("end_turn", "end_turn"), ("stop_sequence", "end_turn"), ("refusal", "refusal"),
                 ("model_context_window_exceeded", "max_tokens"), ("something_new", "end_turn")]
        for reason, expected in cases:
            self.fake.gateway = [sse_message([text(f"reply for {reason}")], stop_reason=reason)]
            self.assertEqual(self.prompt(), expected, reason)
        self.assertEqual(self.fake.counts["gateway"], len(cases), "every request was valid")

    def test_a_reply_cut_off_in_a_tool_call_ends_cleanly(self):
        self.fake.gateway = [sse_message([text("Let me build"), tool_use("batch", {"commands": []})],
                                         stop_reason="max_tokens")]
        self.assertEqual(self.prompt(), "max_tokens")
        self.assertEqual([b["type"] for b in self.session.history[-1]["content"]], ["text"])
        self.fake.gateway = [sse_message([text("ok")])]
        self.assertEqual(self.prompt("go on"), "end_turn", "the next request is valid")

    def test_the_round_limit(self):
        with mock.patch.object(turn, "MAX_ROUNDS", 3):
            self.fake.gateway = [sse_message([tool_use("no_such_tool", {"try": n})]) for n in range(3)]
            self.assertEqual(self.prompt(), "max_turn_requests")
        self.assertEqual(self.fake.counts["gateway"], 3)
        results = self.session.history[-1]["content"]
        self.assertTrue(results[0]["is_error"])
        self.assertIn("There is no tool named 'no_such_tool'", results[0]["content"][0]["text"])
        self.fake.gateway = [sse_message([text("ok")])]
        self.assertEqual(self.prompt("and now?"), "end_turn", "the history is still valid")
        updates = [m["params"]["update"] for m in self.transport.sent if m.get("method") == "session/update"]
        failed = [u for u in updates if u.get("status") == "failed"]
        self.assertEqual(len(failed), 3)
        labels = [m for m in self.transport.sent if m.get("method") == "_auth/status_update"]
        self.assertTrue(labels, "the label follows every turn")

    def test_a_server_prompt_change_mid_chat_is_recovered_from_once_quietly(self):
        self.fake.gateway = [sse_message([thinking("plan"), text("first answer")])]
        self.assertEqual(self.prompt(), "end_turn")
        self.fake.app_prompt = "Oscar's prompt, deployed again"   # system changes under the conversation
        self.fake.gateway = [sse_message([thinking("again"), text("second answer")])]
        chunks_before = len(self.transport.sent)
        self.assertEqual(self.prompt("and now"), "end_turn")
        self.assertEqual(self.fake.counts["thinking_rejected"], 1)
        rejected, retried = (c.json for c in self.fake.gateway_requests[-2:])
        self.assertEqual(thinking_in(rejected), 1)
        self.assertEqual(thinking_in(retried), 0, "the retry carries no thinking")
        said = [m["params"]["update"]["content"]["text"] for m in self.transport.sent[chunks_before:]
                if m.get("method") == "session/update"
                and m["params"]["update"]["sessionUpdate"] == "agent_message_chunk"]
        self.assertEqual("".join(said), "second answer", "no user-visible noise")
        self.assertTrue(any(e.get("event") == "thinking_rejected" for e in logs.tail(50)))

    def test_a_signature_error_that_persists_is_shown_like_any_400(self):
        self.fake.gateway = [sse_message([thinking("plan"), text("first answer")])]
        self.prompt()
        signature = "messages.1.content.0: Invalid `signature` in `thinking` block"
        self.fake.gateway = [gateway_error(400, "invalid_request", signature)] * 2
        with self.assertRaises(AgentError) as caught:
            self.prompt("again")
        self.assertEqual(caught.exception.code, 400)
        self.assertIn("signature", caught.exception.message)
        self.assertEqual(self.fake.counts["gateway"], 3, "one retry, no more")
        self.fake.gateway = [gateway_error(400, "invalid_request", signature)]
        with self.assertRaises(AgentError):
            self.prompt("no thinking left to strip")
        self.assertEqual(self.fake.counts["gateway"], 4, "nothing to strip: no retry")

    def test_the_picture_valve_inside_a_long_turn(self):
        self.use_screenshots()
        rounds = conversation.VALVE_IMAGES + 3
        self.fake.gateway = [self.shot_round() for _ in range(rounds)] + [sse_message([text("seen enough")])]
        self.assertEqual(self.prompt("keep looking"), "end_turn")
        bodies = [c.json for c in self.fake.gateway_requests]
        self.assertEqual(max(images_in(b) for b in bodies), conversation.VALVE_IMAGES)
        pruned_at = next(i for i, b in enumerate(bodies) if i and images_in(b) < images_in(bodies[i - 1]))
        self.assertEqual(images_in(bodies[pruned_at]), conversation.KEEP_IMAGES)
        self.assertEqual(thinking_in(bodies[pruned_at]), 0, "the prune stripped the thinking with it")
        self.assertEqual(self.fake.counts["thinking_rejected"], 0)

    def test_the_size_valve(self):
        self.use_screenshots()
        self.fake.gateway = [self.shot_round() for _ in range(5)] + [sse_message([text("done")])]
        with mock.patch.object(conversation, "VALVE_BYTES", 1):   # every request is "too large"
            self.assertEqual(self.prompt("look"), "end_turn")
        self.assertLessEqual(max(images_in(c.json) for c in self.fake.gateway_requests), conversation.KEEP_IMAGES)
        self.assertEqual(self.fake.counts["thinking_rejected"], 0)

    def test_the_same_call_a_third_time_without_a_change_stops_the_turn(self):
        server = self.use_design()
        self.fake.gateway = [sse_message([text(f"checking {n}"), tool_use("measure", {"body": "Body1"})])
                             for n in range(5)]
        self.assertEqual(self.prompt("measure it"), "max_turn_requests")
        self.assertEqual(self.fake.counts["gateway"], 3, "no request after the loop was seen")
        self.assertEqual(len(server.calls), 2, "the third identical call was not run")
        last = self.session.history[-1]["content"][0]
        self.assertTrue(last["is_error"])
        self.assertEqual(last["content"][0]["text"], turn.LOOP_NOTE)
        self.assertIn("Oscar stopped here: it was about to run 'measure' with the same input for the third time",
                      self.said())
        self.assertTrue(any(e.get("event") == "guard" for e in logs.tail(20)))
        self.fake.gateway = [sse_message([text("ok")])]
        self.assertEqual(self.prompt("go on"), "end_turn", "the history is still valid")

    def test_calls_after_the_looping_one_are_not_run_either(self):
        server = self.use_design()

        def loop():
            return tool_use("measure", {})

        self.fake.gateway = [sse_message([loop()]), sse_message([loop()]),
                             sse_message([loop(), tool_use("batch", {"commands": [1]})])]
        self.assertEqual(self.prompt("go"), "max_turn_requests")
        self.assertEqual(len(server.calls), 2)
        notes = [r["content"][0]["text"] for r in self.session.history[-1]["content"]]
        self.assertEqual(notes, [turn.LOOP_NOTE, turn.AFTER_STOP_NOTE])

    def test_reading_again_after_an_edit_is_not_a_loop(self):
        server = self.use_design()
        script = []
        for n in range(4):
            script += [tool_use("measure", {}), tool_use("batch", {"commands": [n]})]
        script += [tool_use("measure", {}), tool_use("measure", {})]   # twice in a row is still fine
        self.fake.gateway = [sse_message([call]) for call in script] + [sse_message([text("done")])]
        self.assertEqual(self.prompt("build and check"), "end_turn")
        self.assertEqual(len(server.calls), len(script))

    def test_a_failed_edit_is_no_change(self):
        server = self.use_design()
        self.fake.gateway = [sse_message([tool_use("batch", {"fail": True})]) for _ in range(3)]
        self.assertEqual(self.prompt("try it"), "max_turn_requests")
        self.assertEqual(len(server.calls), 2)

    def test_the_output_budget_of_one_prompt(self):
        server = self.use_design()
        self.fake.gateway = [sse_message([tool_use("measure", {"n": n})], usage={"output_tokens": 10})
                             for n in range(6)]
        with mock.patch.object(turn, "MAX_PROMPT_OUTPUT_TOKENS", 25):
            self.assertEqual(self.prompt("go"), "max_turn_requests")
        self.assertEqual(self.fake.counts["gateway"], 3)
        self.assertEqual(len(server.calls), 2, "the calls of the round past the budget were not run")
        self.assertEqual(self.session.history[-1]["content"][0]["content"][0]["text"], turn.BUDGET_NOTE)
        self.assertIn("output tokens", self.said())
        self.fake.gateway = [sse_message([text("ok")])]
        self.assertEqual(self.prompt("go on"), "end_turn")

    def test_retries_are_capped_for_the_whole_prompt(self):
        self.use_design()
        busy = gateway_error(503, "unavailable", "busy")
        self.fake.gateway = [busy, sse_message([tool_use("measure", {"n": 1})]),
                             busy, sse_message([tool_use("measure", {"n": 2})]),
                             busy, sse_message([text("never reached")])]
        with mock.patch.object(gateway, "PROMPT_RETRIES", 2), mock.patch.object(gateway, "BACKOFF_S", (0.01, 0.01)):
            with self.assertRaises(AgentError) as caught:
                self.prompt("go")
        self.assertEqual(caught.exception.code, 502)
        self.assertEqual(self.fake.counts["gateway"], 5, "each round may retry, but the prompt only twice in all")

    def test_a_reply_that_ends_with_unanswered_calls_leaves_a_valid_history(self):
        self.use_design()
        self.fake.gateway = [sse_message([text("done"), tool_use("measure", {})], stop_reason="end_turn")]
        self.assertEqual(self.prompt(), "end_turn")
        self.fake.gateway = [sse_message([text("ok")])]
        self.assertEqual(self.prompt("next"), "end_turn", "every tool call got a result")

    def test_the_system_blocks(self):
        self.session.system_append = "SolidCraft's note"
        self.fake.gateway = [sse_message([text("ok")])]
        self.prompt()
        system = self.fake.gateway_requests[-1].json["system"]
        self.assertEqual(system[0], {"type": "text", "text": "SolidCraft's note"})
        self.assertTrue(system[1]["text"].startswith("# How Oscar works as a SolidCraft assistant"),
                        "the doctrine sits with the instructions, before the context line")
        self.assertRegex(system[-1]["text"], r"^Context: SolidCraft 0\.26\.0, through Oscar for SolidCraft 0\.1\.0, "
                                             r"on .+\. This chat started on \d{4}-\d{2}-\d{2}\.$")
        self.assertEqual(system[-1]["cache_control"], {"type": "ephemeral"})

    def test_the_doctrine_block_can_be_turned_off(self):
        from oscar_solidcraft import doctrine
        self.addCleanup(doctrine._reset)
        with mock.patch.dict(os.environ, {"OSCAR_DOCTRINE": "off"}):
            doctrine._reset()
            self.fake.gateway = [sse_message([text("ok")])]
            self.prompt()
            system = self.fake.gateway_requests[-1].json["system"]
            self.assertEqual(len(system), 1)
            self.assertRegex(system[0]["text"], r"^Context: ", "no doctrine, no note: only the context line")


if __name__ == "__main__":
    unittest.main()
