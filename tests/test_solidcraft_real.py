"""Opt-in: the agent with the REAL SolidCraft MCP server (``solidcraft-cli mcp --headless``, an in-process design
with no window and no approval gate). Skipped unless ``SOLIDCRAFT_CLI`` names the ``solidcraft-cli`` binary.

The model is the fake gateway, scripted like a model would answer: one ``batch`` (sketch on XY, a 40 x 30 rectangle,
finish, extrude 20 mm), then ``measure`` and ``screenshot``, then a closing sentence. The box must really exist:
24,000 mm3, measured by SolidCraft itself.
"""

import json
import os
import sys
import unittest

from support.acp_client import AcpProcess
from support.fake_originshape import sse_message, text, tool_use
from test_acp_e2e import AgentCase

CLI = os.environ.get("SOLIDCRAFT_CLI", "")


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
            found["picture"] = [b["type"] for b in results["toolu_shot"]["content"]]
            return sse_message([text("Your 40 x 30 x 20 mm box is ready.")])

        self.fake.gateway = [
            sse_message([text("Building it."), tool_use("batch", {"commands": steps}, id="toolu_batch")]),
            sse_message([tool_use("measure", {}, id="toolu_measure"), tool_use("screenshot", {}, id="toolu_shot")]),
            closing,
        ]
        answer = agent.request("session/prompt", {"sessionId": sid, "prompt": [
            {"type": "text", "text": "Make a 40 x 30 x 20 mm box."}]}, timeout=180)
        self.assertEqual(answer.get("result"), {"stopReason": "end_turn"}, answer)

        offered = [t["name"] for t in self.fake.gateway_requests[0].json["tools"]]
        for name in ("batch", "execute", "measure", "inspect_design", "screenshot", "list_commands", "undo"):
            self.assertIn(name, offered)
        self.assertNotIn("crash_reports", offered)
        system = self.fake.gateway_requests[0].json["system"]
        self.assertIn("SolidCraft is an independent parametric 3D CAD app", system[1]["text"])

        cards = self.cards(agent, sid)
        self.assertEqual(cards["toolu_batch"][0]["title"], "mcp__solidcraft-app__batch")
        self.assertEqual(cards["toolu_batch"][-1]["status"], "completed", cards["toolu_batch"][-1])
        batch_result = json.loads(cards["toolu_batch"][-1]["content"][0]["content"]["text"])
        self.assertTrue(batch_result["ok"])
        self.assertEqual(batch_result["completed"], 4)
        self.assertAlmostEqual(found["measure"]["total"]["volume_mm3"], 24000.0, places=3)
        self.assertEqual(found["measure"]["body_count"], 1)
        self.assertIn("image", found["picture"], "SolidCraft's render reached the model as a picture")


if __name__ == "__main__":
    sys.exit(unittest.main())
