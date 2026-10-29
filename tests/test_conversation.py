"""conversation: ACP prompt blocks to Anthropic content, the user message merge, cache breakpoints (never more than
four) and the stepwise image budget."""

import base64
import copy
import unittest
from unittest import mock

from oscar_solidcraft import conversation
from oscar_solidcraft.conversation import (KEEP_IMAGES, MAX_IMAGES, PRUNED_IMAGE_NOTE, THINKING_TYPES, append_user,
                                           count_breakpoints, count_images, prune_images, user_content,
                                           with_cache_breakpoints)
from support.fake_originshape import FakeOriginShape

PNG = "iVBORw0KGgo="


def image():
    return {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": PNG}}


def tool_round(n: int, with_image: bool = False) -> list[dict]:
    result = {"type": "tool_result", "tool_use_id": f"t{n}", "content": [{"type": "text", "text": f"r{n}"}]}
    if with_image:
        result["content"].append(image())
    return [{"role": "assistant", "content": [{"type": "thinking", "thinking": "", "signature": f"s{n}"},
                                              {"type": "tool_use", "id": f"t{n}", "name": "measure", "input": {}}]},
            {"role": "user", "content": [result]}]


class UserContentTest(unittest.TestCase):
    def test_solidcraft_prompt_blocks(self):
        prompt = [
            {"type": "text", "text": "Make a 40 mm cube.\n\n[Selected in SolidCraft ...]"},
            {"type": "image", "mimeType": "image/png", "data": PNG},
            {"type": "image", "mimeType": "image/bmp", "data": "Qk0="},
            {"type": "resource", "resource": {"uri": "file:///Users/a/My%20Spec.pdf", "mimeType": "application/pdf",
                                              "blob": "JVBERi0="}},
            {"type": "resource", "resource": {"uri": "file:///notes.txt", "mimeType": "text/plain", "text": "hello"}},
            {"type": "resource", "resource": {"uri": "file:///x.bin", "mimeType": "application/zip", "blob": "UEs="}},
            {"type": "audio", "mimeType": "audio/wav", "data": "UklGRg=="},
            {"type": "text", "text": "   "},
            "junk",
        ]
        blocks = user_content(prompt)
        self.assertEqual(blocks[0], {"type": "text", "text": "Make a 40 mm cube.\n\n[Selected in SolidCraft ...]"})
        self.assertEqual(blocks[1], image())
        self.assertEqual(blocks[2]["type"], "text")
        self.assertIn("image/bmp", blocks[2]["text"])
        self.assertEqual(blocks[3], {"type": "document", "title": "My Spec.pdf",
                                     "source": {"type": "base64", "media_type": "application/pdf", "data": "JVBERi0="}})
        self.assertEqual(blocks[4], {"type": "text", "text": "[Attached file: file:///notes.txt]\nhello"})
        self.assertIn("x.bin", blocks[5]["text"])
        self.assertIn("audio", blocks[6]["text"])
        self.assertEqual(len(blocks), 7, "blank text and junk are dropped")

    def test_credentials_typed_by_the_user_never_reach_the_model(self):
        blocks = user_content([{"type": "text", "text": "my key is sk-ant-api03-" + "A" * 30}])
        self.assertNotIn("sk-ant-api03", blocks[0]["text"])
        self.assertIn("[redacted credential]", blocks[0]["text"])

    def test_oversized_prompts_are_refused_with_a_plain_message(self):
        def refused(prompt) -> str:
            with self.assertRaises(conversation.PromptTooLarge) as caught:
                user_content(prompt)
            self.assertEqual(caught.exception.code, 413)
            self.assertNotIn("auth", caught.exception.message.lower(), "never read as sign-in needed")
            return caught.exception.message

        too_many = [{"type": "text", "text": "x"}] * (conversation.MAX_PROMPT_BLOCKS + 1)
        self.assertIn("too many parts", refused(too_many))
        big_png = base64.b64encode(b"\x89PNG\r\n\x1a\n" + b"\0" * 4000).decode()
        with mock.patch.object(conversation, "MAX_IMAGE_BYTES", 1000):
            self.assertIn("A picture in this message is too large", refused([{"type": "image",
                                                                             "mimeType": "image/png",
                                                                             "data": big_png}]))
        big_pdf = base64.b64encode(b"%PDF-1.7 " + b"\0" * 4000).decode()
        with mock.patch.object(conversation, "MAX_PDF_BYTES", 1000):
            self.assertIn("A PDF in this message is too large", refused([{"type": "resource", "resource": {
                "uri": "file:///a.pdf", "mimeType": "application/pdf", "blob": big_pdf}}]))
        with mock.patch.object(conversation, "MAX_PROMPT_BYTES", 1000):
            self.assertIn("This message is too large", refused([{"type": "text", "text": "y" * 2000}]))

    def test_attachments_that_would_break_every_later_request_become_notes(self):
        blocks = user_content([
            {"type": "image", "mimeType": "image/png", "data": "%%% not base64"},
            {"type": "image", "mimeType": "image/png", "data": base64.b64encode(b"<svg/>").decode()},
            {"type": "resource", "resource": {"uri": "file:///fake.pdf", "mimeType": "application/pdf",
                                              "blob": base64.b64encode(b"MZ not a pdf").decode()}},
            {"type": "resource_link", "name": "n" * 5000, "uri": "file:///" + "u" * 5000},
        ])
        self.assertEqual([b["type"] for b in blocks], ["text"] * 4)
        self.assertIn("not a readable PDF", blocks[2]["text"])
        self.assertLess(len(blocks[3]["text"]), 700, "names and links are clipped")

    def test_a_new_prompt_joins_a_trailing_user_message(self):
        history: list = []
        append_user(history, [{"type": "text", "text": "first"}])
        append_user(history, [{"type": "text", "text": "[The user interrupted your previous step.]\n\nsecond"}])
        self.assertEqual(len(history), 1, "a stopped turn left no answer: one user message, roles still alternate")
        self.assertEqual([b["text"][:5] for b in history[0]["content"]], ["first", "[The "])
        history.append({"role": "assistant", "content": [{"type": "text", "text": "ok"}]})
        append_user(history, [])
        self.assertEqual(history[-1], {"role": "user", "content": [{"type": "text", "text": "(empty message)"}]})


class CacheBreakpointTest(unittest.TestCase):
    SYSTEM = [{"type": "text", "text": "note"}, {"type": "text", "text": "context"}]
    TOOLS = [{"name": "a", "input_schema": {"type": "object"}}, {"name": "b", "input_schema": {"type": "object"}}]

    def history(self, rounds: int) -> list[dict]:
        messages = [{"role": "user", "content": [{"type": "text", "text": "go"}]}]
        for n in range(rounds):
            messages += tool_round(n)
        return messages

    def test_never_more_than_four_and_never_stored(self):
        for rounds in range(0, 6):
            for system, tools in ((self.SYSTEM, self.TOOLS), ([], self.TOOLS), (self.SYSTEM, []), ([], [])):
                history = self.history(rounds)
                before = copy.deepcopy(history)
                s, t, m = with_cache_breakpoints(system, tools, history)
                total = count_breakpoints({"system": s, "tools": t, "messages": m})
                self.assertLessEqual(total, conversation.MAX_BREAKPOINTS)
                self.assertEqual(history, before, "the history itself is never marked")
                self.assertNotIn("cache_control", system[-1] if system else {})
                expected_messages = min(2, sum(1 for x in m if x["role"] == "user"), 4 - bool(system) - bool(tools))
                self.assertEqual(total, bool(system) + bool(tools) + expected_messages, (rounds, len(system)))

    def test_where_the_breakpoints_go(self):
        history = self.history(2)
        s, t, m = with_cache_breakpoints(self.SYSTEM, self.TOOLS, history)
        self.assertIn("cache_control", s[-1])
        self.assertNotIn("cache_control", s[0])
        self.assertIn("cache_control", t[-1])
        self.assertNotIn("cache_control", t[0])
        users = [x for x in m if x["role"] == "user"]
        self.assertIn("cache_control", users[-1]["content"][-1], "the newest user message")
        self.assertIn("cache_control", users[-2]["content"][-1], "and the one before")
        self.assertNotIn("cache_control", users[0]["content"][-1])
        for message in m:
            if message["role"] == "assistant":
                self.assertEqual(count_breakpoints(message), 0, "never on thinking or tool calls")


class ImageBudgetTest(unittest.TestCase):
    def test_nothing_changes_until_the_budget_is_passed_then_all_but_the_newest_three_go(self):
        history = [{"role": "user", "content": [{"type": "text", "text": "look"}, image()]}]
        for n in range(MAX_IMAGES - 1):
            history += tool_round(n, with_image=True)
        self.assertEqual(count_images(history), MAX_IMAGES)
        before = copy.deepcopy(history)
        self.assertEqual(prune_images(history), 0)
        self.assertEqual(history, before, "at the budget: the cached prefix stays untouched")
        history += tool_round(99, with_image=True)
        self.assertEqual(prune_images(history), MAX_IMAGES + 1 - KEEP_IMAGES)
        self.assertEqual(count_images(history), KEEP_IMAGES)
        self.assertEqual(history[0]["content"][1], {"type": "text", "text": PRUNED_IMAGE_NOTE})
        kept = [b for m in history[-6:] for r in m["content"] if r.get("type") == "tool_result"
                for b in r["content"] if b.get("type") == "image"]
        self.assertEqual(len(kept), KEEP_IMAGES, "the newest three survive")
        # Then several rounds go by without any change at all (the prefix stays cached).
        snapshot = copy.deepcopy(history)
        for n in range(MAX_IMAGES - KEEP_IMAGES):
            history += tool_round(200 + n, with_image=True)
            self.assertEqual(prune_images(history), 0)
            self.assertEqual(history[:len(snapshot)], snapshot)
        history += tool_round(300, with_image=True)
        self.assertEqual(prune_images(history), MAX_IMAGES + 1 - KEEP_IMAGES)

    def test_assistant_messages_are_never_touched(self):
        history = [{"role": "assistant", "content": [image()] * 10}]
        self.assertEqual(prune_images(history), 0)

    def test_a_prune_strips_every_thinking_block_and_leaves_a_valid_history(self):
        history = [{"role": "user", "content": [{"type": "text", "text": "look"}, image()]}]
        for n in range(MAX_IMAGES):
            history += tool_round(n, with_image=True)
        history[1]["content"].insert(0, {"type": "redacted_thinking", "data": "opaque"})
        history.append({"role": "assistant", "content": [{"type": "thinking", "thinking": "", "signature": "x"}]})
        before = [(m["role"], [b.get("id") for b in m["content"] if b.get("type") == "tool_use"]) for m in history]
        self.assertGreater(prune_images(history), 0)
        self.assertEqual(sum(1 for m in history for b in m["content"] if b.get("type") in THINKING_TYPES), 0)
        after = [(m["role"], [b.get("id") for b in m["content"] if b.get("type") == "tool_use"]) for m in history]
        self.assertEqual(after, before, "roles and every tool call (with its result) stay")
        self.assertEqual(history[-1]["content"], [{"type": "text", "text": conversation.NO_REPLY_NOTE}])
        history.append({"role": "user", "content": [{"type": "text", "text": "next"}]})
        self.assertEqual(FakeOriginShape(start=False)._invalid({"messages": history}), "",
                         "the API's structural checks pass")

    def test_strip_thinking_alone(self):
        history = [{"role": "user", "content": [{"type": "text", "text": "a"}]}] + tool_round(1)
        self.assertEqual(conversation.strip_thinking(history), 1)
        self.assertEqual([b["type"] for b in history[1]["content"]], ["tool_use"])
        self.assertEqual(conversation.strip_thinking(history), 0)

    def test_the_valve_limit(self):
        history = [{"role": "user", "content": [image() for _ in range(conversation.VALVE_IMAGES)]}]
        self.assertEqual(prune_images(history, limit=conversation.VALVE_IMAGES), 0)
        history[0]["content"].append(image())
        self.assertEqual(prune_images(history, limit=conversation.VALVE_IMAGES),
                         conversation.VALVE_IMAGES + 1 - KEEP_IMAGES)
        self.assertEqual(prune_images(history, limit=0), 0, "never below the newest three")


if __name__ == "__main__":
    unittest.main()
