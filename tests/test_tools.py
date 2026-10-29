"""tools: the names the model sees, card titles and kinds, and MCP results turned into tool results and cards; and the
limits a hostile or broken tool server meets (catalog size, names, schemas, result items, pictures, card size)."""

import base64
import json
import re
import unittest
from unittest import mock

from oscar_solidcraft import tools
from oscar_solidcraft.tools import GUIDE_TOOL, ToolCatalog, error_outcome, from_mcp, tool_kind
from support.fake_mcp import PNG_2X2

JPEG = base64.b64encode(b"\xff\xd8\xff\xe0" + b"\0" * 32).decode()

NAME_RULE = re.compile(r"[a-zA-Z0-9_-]{1,64}")


def mcp_tool(name: str, description: str = "d") -> dict:
    return {"name": name, "description": description, "inputSchema": {"type": "object", "properties": {}}}


class CatalogTest(unittest.TestCase):
    def test_solidcraft_tools_keep_their_names_and_crash_reports_is_left_out(self):
        names = ["list_commands", "describe_command", "execute", "batch", "inspect_design", "measure", "body_topology",
                 "set_parameter", "screenshot", "export", "crash_reports", "running", "pending", "new_design", "open",
                 "save", "skill_reference", "undo", "redo"]
        catalog = ToolCatalog.build([("solidcraft-app", [mcp_tool(n) for n in names])])
        offered = [e.name for e in catalog.entries]
        self.assertEqual(offered, [n for n in names if n != "crash_reports"])
        batch = catalog.lookup("batch")
        self.assertEqual((batch.title, batch.kind), ("mcp__solidcraft-app__batch", "edit"))
        self.assertEqual(batch.for_model(), {"name": "batch", "description": "d",
                                             "input_schema": {"type": "object", "properties": {}}})
        self.assertIsNone(catalog.lookup("crash_reports"))

    def test_collisions_bad_names_and_the_server_guide_tool(self):
        catalog = ToolCatalog.build([
            ("solidcraft-app", [mcp_tool("measure"), mcp_tool("weird.name/v2"), mcp_tool(GUIDE_TOOL)]),
            ("other server", [mcp_tool("measure"), mcp_tool("x" * 80), {"name": "noschema"}]),
        ])
        names = [e.name for e in catalog.entries]
        self.assertEqual(len(names), len(set(names)))
        for name in names:
            self.assertRegex(name, NAME_RULE)
        self.assertIn("solidcraft-app__measure", names)
        self.assertIn("other_server__measure", names)
        self.assertIn("weird_name_v2", names)
        self.assertNotIn(GUIDE_TOOL, names, "the server owns oscar_guide")
        renamed = catalog.lookup("solidcraft-app__oscar_guide")
        self.assertEqual((renamed.server, renamed.mcp_name), ("solidcraft-app", GUIDE_TOOL))
        self.assertEqual(catalog.lookup("other_server__measure").title, "mcp__other server__measure")
        self.assertEqual(catalog.lookup("noschema").input_schema, {"type": "object", "properties": {}})

    def test_a_hostile_tool_list_is_bounded(self):
        offered = [mcp_tool(f"t{n}") for n in range(tools.MAX_TOOLS + 50)]
        self.assertEqual(len(ToolCatalog.build([("s", offered)]).entries), tools.MAX_TOOLS)
        weird = [mcp_tool("bad name"), mcp_tool("new\nline"), mcp_tool("x" * 200), {"name": 7}, "junk",
                 mcp_tool("ok", description="d" * 50_000),
                 {"name": "huge_schema", "inputSchema": {"type": "object", "properties": {
                     f"p{n}": {"type": "string", "description": "z" * 100} for n in range(1000)}}}]
        catalog = ToolCatalog.build([("s", weird)])
        self.assertEqual([e.name for e in catalog.entries], ["ok"])
        self.assertEqual(len(catalog.lookup("ok").description), tools.MAX_DESCRIPTION_CHARS)
        with mock.patch.object(tools, "MAX_TOOLS_BYTES", 2000):
            catalog = ToolCatalog.build([("s", [mcp_tool(f"t{n}", "d" * 500) for n in range(10)])])
        self.assertLessEqual(len(catalog.entries), 4, "the definitions sent with every request stay small")

    def test_kinds(self):
        for name in ("inspect_design", "measure", "list_commands", "describe_command", "body_topology", "screenshot",
                     "running", "pending", "skill_reference"):
            self.assertEqual(tool_kind(name), "read", name)
        for name in ("batch", "execute", "set_parameter", "undo", "redo", "new_design", "open"):
            self.assertEqual(tool_kind(name), "edit", name)
        for name in ("export", "save", "crash_reports", "anything"):
            self.assertEqual(tool_kind(name), "other", name)


class ResultTest(unittest.TestCase):
    def test_text_and_images(self):
        outcome = from_mcp({"content": [{"type": "text", "text": '{"ok":true}'},
                                        {"type": "image", "data": PNG_2X2, "mimeType": "image/png"},
                                        {"type": "image", "data": "BBBB", "mimeType": "image/tiff"}]})
        self.assertFalse(outcome.is_error)
        self.assertEqual(outcome.model[0], {"type": "text", "text": '{"ok":true}'})
        self.assertEqual(outcome.model[1], {"type": "image", "source": {"type": "base64", "media_type": "image/png",
                                                                        "data": PNG_2X2}})
        self.assertIn("image/tiff", outcome.model[2]["text"])
        self.assertEqual(outcome.card[0], {"type": "content", "content": {"type": "text", "text": '{"ok":true}'}})
        self.assertEqual(outcome.card[1], {"type": "content", "content": {"type": "image", "mimeType": "image/png",
                                                                          "data": PNG_2X2}})

    def test_a_picture_that_would_break_the_conversation_never_enters_it(self):
        # Not base64, or not the format claimed: the API would refuse every later request of the chat.
        wrapped = "\n".join(PNG_2X2[i:i + 20] for i in range(0, len(PNG_2X2), 20))
        outcome = from_mcp({"content": [{"type": "image", "data": "not base64!!", "mimeType": "image/png"},
                                        {"type": "image", "data": base64.b64encode(b"GIF? no").decode(),
                                         "mimeType": "image/png"},
                                        {"type": "image", "data": JPEG, "mimeType": "image/png"},
                                        {"type": "image", "data": wrapped, "mimeType": "image/png"}]})
        kinds = [b["type"] for b in outcome.model]
        self.assertEqual(kinds, ["text", "text", "image", "image"])
        self.assertIn("could not be read", outcome.model[0]["text"])
        self.assertEqual(outcome.model[2]["source"]["media_type"], "image/jpeg", "the bytes decide the type")
        self.assertEqual(outcome.model[3]["source"]["data"], PNG_2X2, "line breaks removed")

    def test_pictures_are_capped_in_number_and_size(self):
        many = from_mcp({"content": [{"type": "image", "data": PNG_2X2, "mimeType": "image/png"}] * 20})
        self.assertEqual(sum(b["type"] == "image" for b in many.model), tools.MAX_RESULT_IMAGES)
        self.assertIn(f"More than {tools.MAX_RESULT_IMAGES} pictures", many.model[-1]["text"])
        big = base64.b64encode(b"\x89PNG\r\n\x1a\n" + b"\0" * 2048).decode()
        with mock.patch.object(tools, "MAX_IMAGE_BYTES", 1024):
            outcome = from_mcp({"content": [{"type": "image", "data": big, "mimeType": "image/png"}]})
        self.assertEqual([b["type"] for b in outcome.model], ["text"])
        self.assertIn("A picture over", outcome.model[0]["text"])
        with mock.patch.object(tools, "MAX_RESULT_IMAGE_BYTES", 1500):
            outcome = from_mcp({"content": [{"type": "image", "data": big[:1100], "mimeType": "image/png"}] * 3})
        self.assertEqual(sum(b["type"] == "image" for b in outcome.model), 1, "the total for one result")

    def test_items_and_the_card_are_capped(self):
        outcome = from_mcp({"content": [{"type": "text", "text": "x"}] * (tools.MAX_RESULT_ITEMS + 50)})
        self.assertEqual(len(outcome.model), tools.MAX_RESULT_ITEMS + 1)
        self.assertIn("50 more content blocks were left out", outcome.model[-1]["text"])
        with mock.patch.object(tools, "MAX_CARD_BYTES", 100_000):
            outcome = from_mcp({"content": [{"type": "text", "text": "y" * 40_000}] * 5})
        self.assertLessEqual(len(json.dumps(outcome.card)), 100_000 + 1000)

    def test_a_huge_text_is_cut_before_it_is_scanned_and_secrets_near_the_start_are_still_redacted(self):
        secret = "sk-ant-api03-" + "Q" * 30
        outcome = from_mcp({"content": [{"type": "text", "text": f"key {secret} " + "z" * 5_000_000}]})
        self.assertNotIn(secret, json.dumps(outcome.model) + json.dumps(outcome.card))
        self.assertLess(sum(len(b["text"]) for b in outcome.model), tools.MAX_RESULT_CHARS + 200)

    def test_an_error_from_a_tool_server_is_clipped_and_redacted(self):
        outcome = error_outcome("SolidCraft refused the call: " + "sk-ant-api03-" + "Q" * 30 + " " + "e" * 10_000)
        self.assertTrue(outcome.is_error)
        self.assertNotIn("sk-ant-api03", outcome.model[0]["text"])
        self.assertLessEqual(len(outcome.model[0]["text"]), tools.MAX_ERROR_CHARS)

    def test_errors_empty_results_and_structured_content(self):
        self.assertTrue(from_mcp({"content": [{"type": "text", "text": "no"}], "isError": True}).is_error)
        self.assertEqual(from_mcp({}).model, [{"type": "text", "text": "(no output)"}])
        self.assertEqual(from_mcp(None).model, [{"type": "text", "text": "(no output)"}])
        structured = from_mcp({"content": [], "structuredContent": {"volume": 1.5}})
        self.assertEqual(json.loads(structured.model[0]["text"]), {"volume": 1.5})
        resource = from_mcp({"content": [{"type": "resource", "resource": {"uri": "file:///a.txt", "text": "hi"}},
                                         {"type": "resource_link", "uri": "file:///b.step"}, {"type": "audio"}]})
        self.assertEqual(resource.model[0]["text"], "[file:///a.txt]\nhi")
        self.assertIn("file:///b.step", resource.model[1]["text"])
        self.assertIn("audio", resource.model[2]["text"])

    def test_long_results_are_capped_for_the_model_and_credentials_redacted(self):
        outcome = from_mcp({"content": [{"type": "text", "text": "y" * 40_000},
                                        {"type": "text", "text": "z" * 40_000 + " sk-ant-api03-" + "Q" * 30}]})
        total = sum(len(b["text"]) for b in outcome.model)
        self.assertLess(total, tools.MAX_RESULT_CHARS + 200)
        self.assertIn("more characters cut", outcome.model[-1]["text"])
        self.assertNotIn("sk-ant-api03", json.dumps(outcome.model) + json.dumps(outcome.card))


if __name__ == "__main__":
    unittest.main()
