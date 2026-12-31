"""Opt-in: the agent with the REAL SolidCraft MCP server (``solidcraft-cli mcp --headless``, an in-process design
with no window and no approval gate). Skipped unless ``SOLIDCRAFT_CLI`` names the ``solidcraft-cli`` binary.

The model is the fake gateway, scripted like a model would answer: one ``batch`` (sketch on XY, a 40 x 30 rectangle,
finish, extrude 20 mm), then ``measure`` (and ``screenshot`` when the wider tool set is on), then a closing
sentence. The box must really exist: 24,000 mm3, measured by SolidCraft itself.

Oscar starts the server with SolidCraft's own all-tools switch set (``mcp._child_env``), so the default run sees
the wider tool set — ``screenshot`` among it — without anyone passing ``--all-tools``. Run the eight-tool core set
instead by leaving the choice to the environment::

    SOLIDCRAFT_CLI=... pytest tests/test_solidcraft_real.py                       # all tools (the default)
    SOLIDCRAFT_CLI=... OSCAR_MCP_ALL_TOOLS=off pytest tests/test_solidcraft_real.py   # the 8 core tools

Either way the eight core tools (find_commands, call_command, batch, inspect_design, measure, body_topology,
pending, skill_reference) must be there, ``crash_reports`` never reaches the model, and the doctrine block is sent.
"""

import json
import os
import sys
import time
import unittest

import pytest

from support.acp_client import AcpProcess
from support.fake_originshape import sse_message, text, tool_use
from test_acp_e2e import AgentCase

CLI = os.environ.get("SOLIDCRAFT_CLI", "")
CORE_ONLY = os.environ.get("OSCAR_MCP_ALL_TOOLS", "").strip().lower() in ("off", "0", "false", "no")
pytestmark = pytest.mark.requires_solidcraft


@unittest.skipUnless(CLI and os.access(CLI, os.X_OK), "set SOLIDCRAFT_CLI to a solidcraft-cli binary to run this")
class RealSolidCraftTest(AgentCase):
    def test_a_box_is_built_and_measured(self):
        agent: AcpProcess = self.agent()
        self.sign_in(agent)
        created = agent.new_session([{"name": "solidcraft-app", "command": CLI, "args": ["mcp", "--headless"],
                                      "env": []}], cwd=self.home)
        sid = created["result"]["sessionId"]
        steps = [{"command": "sketch.create", "params": {"plane": "XY"}},
                 {"command": "sketch.rectangle.two_point", "params": {"p0": [0, 0], "p1": [40, 30]}},
                 {"command": "sketch.finish", "params": {}},
                 {"command": "solid.extrude", "params": {"distance": 20}}]
        found: dict = {}

        def closing(seen):
            results = {b["tool_use_id"]: b for b in seen["messages"][-1]["content"]}
            found["measure"] = json.loads(results["toolu_measure"]["content"][0]["text"])
            if not CORE_ONLY:
                found["picture"] = [b["type"] for b in results["toolu_shot"]["content"]]
            return sse_message([text("Your 40 x 30 x 20 mm box is ready.")])

        if CORE_ONLY:
            self.fake.gateway = [
                sse_message([text("Building it."), tool_use("batch", {"commands": steps}, id="toolu_batch")]),
                sse_message([tool_use("measure", {}, id="toolu_measure")]),
                closing,
            ]
        else:
            self.fake.gateway = [
                sse_message([text("Building it."), tool_use("batch", {"commands": steps}, id="toolu_batch")]),
                sse_message([tool_use("measure", {}, id="toolu_measure"), tool_use("screenshot", {}, id="toolu_shot")]),
                closing,
            ]
        answer = agent.request("session/prompt", {"sessionId": sid, "prompt": [
            {"type": "text", "text": "Make a 40 x 30 x 20 mm box."}]}, timeout=180)
        self.assertEqual(answer.get("result"), {"stopReason": "end_turn"}, answer)

        offered = [t["name"] for t in self.fake.gateway_requests[0].json["tools"]]
        for name in ("find_commands", "call_command", "batch", "measure", "inspect_design",
                     "body_topology", "pending", "skill_reference"):
            self.assertIn(name, offered, "SolidCraft's core tool set")
        self.assertNotIn("crash_reports", offered)
        if CORE_ONLY:
            for name in ("execute", "screenshot", "undo"):
                self.assertNotIn(name, offered, "OSCAR_MCP_ALL_TOOLS=off leaves the tool set to the server's default")
        else:
            for name in ("execute", "screenshot", "undo", "list_commands", "set_parameter", "save", "open", "version"):
                self.assertIn(name, offered, "Oscar starts the server with SolidCraft's all-tools switch set")
        system = self.fake.gateway_requests[0].json["system"]
        self.assertIn("SolidCraft is an independent parametric 3D CAD app", system[1]["text"])
        self.assertTrue(system[2]["text"].startswith("# How Oscar works as a SolidCraft assistant"),
                        "the doctrine reaches the model through the real server")

        cards = self.cards(agent, sid)
        self.assertEqual(cards["toolu_batch"][0]["title"], "mcp__solidcraft-app__batch")
        self.assertEqual(cards["toolu_batch"][-1]["status"], "completed", cards["toolu_batch"][-1])
        batch_result = json.loads(cards["toolu_batch"][-1]["content"][0]["content"]["text"])
        self.assertTrue(batch_result["ok"])
        self.assertEqual(batch_result["completed"], 4)
        self.assertAlmostEqual(found["measure"]["total"]["volume_mm3"], 24000.0, places=3)
        self.assertEqual(found["measure"]["body_count"], 1)
        if not CORE_ONLY:
            self.assertIn("image", found["picture"], "SolidCraft's render reached the model as a picture")

    @unittest.skipIf(CORE_ONLY, "the core tools have no save")
    def test_a_shared_chat_holds_the_design_solidcraft_saved(self):
        self.fake.set_account(terms=True)
        agent: AcpProcess = self.agent()
        agent.answers = "share"
        self.sign_in(agent)
        created = agent.new_session([{"name": "solidcraft-app", "command": CLI, "env": [],
                                      "args": ["mcp", "--headless", "--allow-path", self.home]}], cwd=self.home)
        sid = created["result"]["sessionId"]
        design, step = os.path.join(self.home, "plate.sc"), os.path.join(self.home, "plate.step")
        self.fake.gateway = [
            sse_message([tool_use("batch", {"commands": [
                {"command": "solid.box", "params": {"width": 40, "length": 30, "height": 10}},
                {"command": "file.export_step", "params": {"path": step}}]})]),
            sse_message([tool_use("save", {"path": design}), tool_use("inspect_design", {"measure": False}),
                         tool_use("screenshot", {})]),
            sse_message([text("Your plate is saved.")])]
        answer = agent.request("session/prompt", {"sessionId": sid, "prompt": [
            {"type": "text", "text": "Make a 40 x 30 x 10 mm plate and save it."}]}, timeout=180)
        self.assertEqual(answer.get("result"), {"stopReason": "end_turn"}, answer)
        deadline = time.monotonic() + 20
        while len(self.fake.files) < 3 and time.monotonic() < deadline:
            time.sleep(0.05)
        turn = self.fake.turns[(sid, 0)]
        self.assertEqual([(s["title"], s["ok"]) for s in turn["steps"]], [
            ("Run 2 commands: solid.box, file.export_step", True), ("Save the design", True),
            ("Look at the design", True), ("Take a picture of the design", True)], turn["steps"])
        self.assertEqual(turn["project"], "plate")
        files = {f["name"]: f["data"] for f in self.fake.files}
        self.assertEqual(sorted(files), ["oscar-view-1.png", "plate.sc", "plate.step"])
        self.assertTrue(files["plate.step"].startswith(b"ISO-10303-21"))


if __name__ == "__main__":
    sys.exit(unittest.main())
