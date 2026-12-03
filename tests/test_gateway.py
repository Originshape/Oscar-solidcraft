"""gateway: the SSE parser, the message builder, the error table, the headers, and whole rounds against the fake
OriginShape gateway (retries, rate limits, sign-in renewal, cancellation)."""

import asyncio
import json
import os
import time
import unittest
from unittest import mock

from oscar_solidcraft import gateway
from oscar_solidcraft.auth import discovery, keystore, session
from oscar_solidcraft.auth.transport import TokenSet
from oscar_solidcraft.errors import AgentError, SignInRequired
from oscar_solidcraft.gateway import (MessageBuilder, RateLimited, Retryable, SseParser, StreamError, http_error,
                                      request_headers)
from oscar_solidcraft.jsonrpc import MAX_DEPTH
from support.fake_originshape import (FakeOriginShape, gateway_error, raw_reply, redacted, sse_error, sse_message,
                                      streamed, text, thinking, tool_use)

APP = "https://app.originshape.design"


def builder_for(body: bytes, chunk: int = 1) -> tuple[MessageBuilder, list, list]:
    texts, thoughts = [], []
    builder = MessageBuilder(texts.append, thoughts.append)
    parser = SseParser()
    for i in range(0, len(body), chunk):
        for event, data in parser.feed(body[i:i + chunk]):
            builder.handle(event, data)
    return builder, texts, thoughts


class SseParserTest(unittest.TestCase):
    def test_events_survive_any_chunking_and_line_endings(self):
        stream = (b": a comment\r\nevent: one\r\ndata: {\"a\":\r\ndata: 1}\r\n\r\n"
                  b"event: two\ndata: caf\xc3\xa9\n\ndata: no event name\n\n")
        for size in (1, 2, 3, 7, len(stream)):
            parser = SseParser()
            events = [e for i in range(0, len(stream), size) for e in parser.feed(stream[i:i + size])]
            self.assertEqual(events, [("one", '{"a":\n1}'), ("two", "café"), ("message", "no event name")], size)

    def test_an_unfinished_event_waits(self):
        parser = SseParser()
        self.assertEqual(parser.feed(b"event: x\ndata: 1\n"), [])
        self.assertEqual(parser.feed(b"\n"), [("x", "1")])

    def test_an_endless_line_or_event_is_cut_off(self):
        with mock.patch.object(gateway, "MAX_EVENT_BYTES", 100):
            with self.assertRaises(StreamError) as caught:
                SseParser().feed(b"data: " + b"x" * 200)
            self.assertEqual(caught.exception.error_type, "invalid_stream")
            parser = SseParser()
            with self.assertRaises(StreamError):
                for _ in range(10):
                    parser.feed(b"data: " + b"y" * 30 + b"\n")   # many lines, one event


class MessageBuilderTest(unittest.TestCase):
    def test_thinking_text_and_a_tool_call_split_one_byte_at_a_time(self):
        call = tool_use("batch", {"commands": [{"command": "sketch.create", "params": {"plane": "XY"}}]}, id="toolu_9")
        body = sse_message([thinking("Let me plan.", "sig-ABC"), redacted("opaque"), text("Making it now: é"),
                            call]).body
        builder, texts, thoughts = builder_for(body)
        message = builder.result()
        self.assertEqual("".join(texts), "Making it now: é")
        self.assertEqual("".join(thoughts), "Let me plan.")
        self.assertTrue(builder.streamed)
        self.assertEqual(message.stop_reason, "tool_use")
        self.assertEqual(message.content, [
            {"type": "thinking", "thinking": "Let me plan.", "signature": "sig-ABC"},
            {"type": "redacted_thinking", "data": "opaque"},
            {"type": "text", "text": "Making it now: é"},
            {"type": "tool_use", "id": "toolu_9", "name": "batch",
             "input": {"commands": [{"command": "sketch.create", "params": {"plane": "XY"}}]}}])
        self.assertEqual(message.bad_inputs, set())

    def test_empty_text_is_dropped_and_a_cut_off_reply_loses_its_tool_calls(self):
        body = sse_message([text("partial"), tool_use("measure", {"x": 1})], stop_reason="max_tokens").body
        message = builder_for(body, 5)[0].result()
        self.assertEqual(message.stop_reason, "max_tokens")
        self.assertEqual([b["type"] for b in message.content], ["text"])
        empty = sse_message([thinking("", "sig"), text("")]).body
        self.assertEqual([b["type"] for b in builder_for(empty)[0].result().content], ["thinking"])

    def test_a_tool_input_that_is_not_an_object_is_flagged(self):
        body = sse_message([tool_use("measure", {"x": 1}, id="toolu_b")]).body
        body = body.replace(b'"partial_json": "{\\"x\\": 1}"', b'"partial_json": "[1, 2"')
        message = builder_for(body)[0].result()
        self.assertEqual(message.bad_inputs, {"toolu_b"})
        self.assertEqual(message.content[0]["input"], {})
        self.assertNotIn("_bad_input", message.content[0])

    def test_a_tool_input_nested_too_deeply_is_flagged_not_kept(self):
        # The model's output enters the history; something deeper than any request may carry would break every later
        # request (json.dumps and copy.deepcopy recurse), so it is refused like an input that is not JSON.
        deep = {"a": 1}
        for _ in range(MAX_DEPTH + 5):
            deep = {"a": deep}
        message = builder_for(sse_message([tool_use("measure", deep, id="toolu_d")], json_piece=400).body, 4096)[0]
        message = message.result()
        self.assertEqual(message.bad_inputs, {"toolu_d"})
        self.assertEqual(message.content[0]["input"], {})

    def test_odd_usage_and_indexes_are_ignored(self):
        builder = MessageBuilder()
        builder.handle("message_start", json.dumps({"type": "message_start", "message": {"usage": [1, 2]}}))
        builder.handle("content_block_stop", json.dumps({"type": "content_block_stop", "index": [0]}))
        builder.handle("content_block_delta", json.dumps({"type": "content_block_delta", "index": {"a": 1},
                                                          "delta": "x"}))
        builder.handle("message_delta", json.dumps({"type": "message_delta", "delta": {"stop_reason": "end_turn"},
                                                    "usage": {"output_tokens": 5}}))
        self.assertEqual(builder.usage, {"output_tokens": 5})

    def test_an_error_event_raises(self):
        with self.assertRaises(StreamError) as caught:
            builder_for(sse_error("overloaded_error", "Overloaded").body, 64)
        self.assertEqual(caught.exception.error_type, "overloaded_error")


class ErrorTableTest(unittest.TestCase):
    def body(self, code, message="m", **extra):
        return json.dumps({"type": "error", "error": {"type": "x", "code": code, "message": message, **extra}}).encode()

    def test_the_table(self):
        credits = http_error(402, {}, self.body("insufficient_credits", action_url=APP + "/billing"), app_url=APP)
        self.assertEqual((credits.code, credits.message),
                         (402, "You're out of OriginShape credits. Add more at https://app.originshape.design/billing"))
        long_chat = http_error(402, {}, self.body("insufficient_credits", details={"available_credits": 3.5}),
                               app_url=APP)
        self.assertIn("(3.5)", long_chat.message)
        waitlisted = http_error(403, {}, self.body("waitlisted", action_url=APP + "/waitlist"), app_url=APP)
        self.assertIn("waiting for approval", waitlisted.message)
        self.assertIn(APP + "/waitlist", waitlisted.message)
        suspended = http_error(403, {}, self.body("suspended", "Your account is suspended."), app_url=APP)
        self.assertEqual(suspended.message, "Your account is suspended.")
        self.assertIsInstance(http_error(429, {"retry-after": "3"}, self.body("rate_limited"), app_url=APP),
                              RateLimited)
        daily = http_error(429, {"retry-after": "40000"}, self.body("rate_limited", "Daily usage limit reached."),
                           app_url=APP)
        self.assertEqual((type(daily), daily.code), (AgentError, 429))
        for status in (500, 502, 503, 529):
            self.assertIsInstance(http_error(status, {}, b"<html>", app_url=APP), Retryable)
        self.assertEqual(http_error(501, {}, self.body("llm_not_configured"), app_url=APP).message,
                         "The OriginShape server has no AI model configured.")
        self.assertIn("too large", http_error(413, {}, self.body("request_too_large"), app_url=APP).message)
        refused = http_error(400, {}, self.body("invalid_request", "messages.3: Unauthorized OAuth thing"), app_url=APP)
        self.assertEqual(refused.code, 400)
        self.assertIsInstance(http_error(401, {}, b"", app_url=APP), SignInRequired)
        for message in ("messages.3.content.0: Invalid `signature` in `thinking` block",
                        "This thinking block is bound to a different conversation."):
            rejected = http_error(400, {}, self.body("invalid_request", message), app_url=APP)
            self.assertIsInstance(rejected, gateway.ThinkingRejected, message)
            self.assertEqual(rejected.code, 400)
        self.assertNotIsInstance(http_error(400, {}, self.body("invalid_request", "max_tokens too large"), app_url=APP),
                                 gateway.ThinkingRejected)

    def test_no_message_but_sign_in_ever_says_auth(self):
        hostile = self.body("forbidden", "Unauthorized: OAuth https://x.example/oauth/ author",
                            action_url="https://evil.example/oauth/billing")
        for status in (400, 402, 403, 404, 409, 413, 422, 429, 501):
            error = http_error(status, {"retry-after": "999"}, hostile, app_url=APP)
            if isinstance(error, AgentError) and not isinstance(error, SignInRequired):
                self.assertNotIn("auth", error.message.lower(), status)
                self.assertNotEqual(error.code, -32000)


class HeadersTest(unittest.TestCase):
    def test_the_contract_headers(self):
        headers = request_headers("3f1c-session", "0.26.0")
        self.assertEqual(headers["x-oscar-client"], "oscar-solidcraft/0.1.1+solidcraft-0.26.0")
        self.assertEqual(headers["User-Agent"], "Oscar-SolidCraft/0.1.1")
        self.assertEqual(headers["x-oscar-session"], "3f1c-session")
        self.assertRegex(headers["x-oscar-project"], r"^[0-9a-f]{32}$")
        self.assertEqual(headers["anthropic-version"], "2023-06-01")
        self.assertEqual(gateway.client_header("0.26 beta (x)"), "oscar-solidcraft/0.1.1+solidcraft-0.26betax")
        self.assertEqual(gateway.client_header(""), "oscar-solidcraft/0.1.1")
        self.assertNotIn(" ", gateway.client_header("a b c"))

    def test_the_body(self):
        body = gateway.request_body("origin1", 32000, [{"type": "text", "text": "s"}], [], [])
        self.assertEqual(body["thinking"], {"type": "adaptive", "display": "summarized"})
        self.assertEqual(json.loads(gateway.encode_body(body)), body)
        self.assertTrue(body["stream"])
        self.assertNotIn("tools", body)


class RoundTest(unittest.TestCase):
    """Whole rounds against the fake gateway with a real sign-in."""

    def setUp(self):
        for reset in (discovery.clear_cache, session.reset_sessions, keystore.reset_memory):
            reset()
            self.addCleanup(reset)
        self.fake = FakeOriginShape()
        self.addCleanup(self.fake.close)
        patcher = mock.patch.dict(os.environ, {"OSCAR_API_URL": self.fake.url})
        patcher.start()
        self.addCleanup(patcher.stop)
        data = self.fake.issue_tokens()
        self.auth = session.get_session(self.fake.url)
        self.auth.complete_sign_in(TokenSet(data["access_token"], data["refresh_token"], 900))
        self.texts: list[str] = []
        self.thoughts: list[str] = []
        self.sleeps: list[float] = []

    def complete(self, messages=None, *, timeout=20):
        async def on_text(t):
            self.texts.append(t)

        async def on_thinking(t):
            self.thoughts.append(t)

        async def sleep(seconds):
            self.sleeps.append(seconds)

        body = gateway.request_body("origin1", 1000, [{"type": "text", "text": "ctx"}], [],
                                    messages or [{"role": "user", "content": [{"type": "text", "text": "hi"}]}])
        coroutine = gateway.complete(self.auth, gateway.encode_body(body), request_headers("sess-1", "0.26.0"),
                                     on_text=on_text,
                                     on_thinking=on_thinking, sleep=sleep)
        return asyncio.run(asyncio.wait_for(coroutine, timeout))

    def test_a_streamed_round(self):
        self.fake.gateway = [streamed(sse_message([thinking("hmm", "sig1"), text("Hello there")]), chunk_size=5)]
        message = self.complete()
        self.assertEqual("".join(self.texts), "Hello there")
        self.assertEqual("".join(self.thoughts), "hmm")
        self.assertEqual(message.content[0], {"type": "thinking", "thinking": "hmm", "signature": "sig1"})
        call = self.fake.gateway_requests[-1]
        self.assertEqual(call.headers["x-oscar-client"], "oscar-solidcraft/0.1.1+solidcraft-0.26.0")
        self.assertEqual(call.headers["user-agent"], "Oscar-SolidCraft/0.1.1")
        self.assertTrue(call.headers["authorization"].startswith("Bearer fake-at-"))
        self.assertEqual(call.json["thinking"], {"type": "adaptive", "display": "summarized"})

    def test_server_trouble_is_retried_twice_then_reported(self):
        self.fake.gateway = [gateway_error(503, "upstream_error"), gateway_error(502, "upstream_error"),
                             sse_message([text("third time")])]
        self.assertEqual(self.complete().content, [{"type": "text", "text": "third time"}])
        self.assertEqual(self.sleeps, list(gateway.BACKOFF_S))
        self.fake.gateway = [gateway_error(500, "upstream_error")] * 3
        with self.assertRaises(AgentError) as caught:
            self.complete()
        self.assertEqual(caught.exception.message, gateway.UNREACHABLE_MESSAGE)

    def test_a_dropped_connection_after_text_says_so_then_retries(self):
        self.fake.gateway = [sse_message([text("Half an ans")], stop=False), sse_message([text("Whole answer")])]
        message = self.complete()
        self.assertEqual(message.content, [{"type": "text", "text": "Whole answer"}])
        self.assertEqual("".join(self.texts), "Half an ans" + gateway.DROPPED_NOTE + "Whole answer")
        self.fake.gateway = [sse_error("overloaded_error"), sse_message([text("fine")])]
        self.assertEqual(self.complete().content, [{"type": "text", "text": "fine"}])

    def test_rate_limits_wait_then_give_up(self):
        self.fake.gateway = [gateway_error(429, "rate_limited", headers={"Retry-After": "2"}),
                             sse_message([text("ok")])]
        self.complete()
        self.assertEqual(self.sleeps, [2.0])
        self.sleeps.clear()
        self.fake.gateway = [gateway_error(429, "rate_limited", headers={"Retry-After": "1"})] * 3
        with self.assertRaises(AgentError) as caught:
            self.complete()
        self.assertEqual((caught.exception.code, self.sleeps), (429, [1.0, 1.0]))

    def test_an_endless_answer_is_cut_off_and_not_retried(self):
        self.fake.gateway = [raw_reply(sse_message([text("z" * 5000)]).body)] * 3
        with mock.patch.object(gateway, "MAX_STREAM_BYTES", 2000):
            with self.assertRaises(AgentError) as caught:
                self.complete()
        self.assertEqual(caught.exception.code, 502)
        self.assertIn("too long", caught.exception.message)
        self.assertEqual(self.fake.counts["gateway"], 1, "a server that floods is not asked again")

    def test_out_of_credits_is_an_error_not_a_reply(self):
        self.fake.set_account(balance=0.0)
        with self.assertRaises(AgentError) as caught:
            self.complete()
        self.assertEqual(caught.exception.code, 402)
        self.assertEqual(caught.exception.message,
                         f"You're out of OriginShape credits. Add more at {self.fake.url}/billing")
        self.assertEqual(self.texts, [])

    def test_a_401_renews_the_sign_in_once_then_asks_to_sign_in(self):
        token = self.auth.access_token()
        self.fake.reject_token(token)
        self.fake.gateway = [sse_message([text("after renewal")])]
        self.assertEqual(self.complete().content[0]["text"], "after renewal")
        self.assertEqual(self.fake.counts["token:refresh_token"], 1)
        self.fake.gateway = [gateway_error(401, "unauthorized")] * 2
        with self.assertRaises(SignInRequired) as caught:
            self.complete()
        self.assertEqual((caught.exception.code, caught.exception.message),
                         (-32000, "Your OriginShape sign-in has ended. Sign in again."))
        self.assertFalse(self.auth.has_session())

    def test_cancelling_stops_the_stream_at_once(self):
        import threading

        hang = threading.Event()
        self.addCleanup(hang.set)
        self.fake.gateway = [streamed(sse_message([text("never finishes")], stop=False), chunk_size=40, hang=hang)]

        async def scenario():
            async def on_text(t):
                self.texts.append(t)

            body = gateway.request_body("origin1", 1000, [], [], [{"role": "user", "content": "hi"}])
            task = asyncio.create_task(gateway.complete(self.auth, gateway.encode_body(body), request_headers("s", ""),
                                                        on_text=on_text, on_thinking=on_text))
            while not self.texts:
                await asyncio.sleep(0.01)
            start = time.monotonic()
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await task
            return time.monotonic() - start

        took = asyncio.run(asyncio.wait_for(scenario(), 10))
        self.assertLess(took, 0.5)


if __name__ == "__main__":
    unittest.main()
