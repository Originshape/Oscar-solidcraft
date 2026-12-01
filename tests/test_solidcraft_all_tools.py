"""Opt-in: the all-tools surface against the REAL SolidCraft binary. Skipped unless ``SOLIDCRAFT_CLI`` names it.

Oscar starts the server with SolidCraft's own ``SOLIDCRAFT_MCP_ALL_TOOLS`` switch set (``mcp._child_env``), so the
session offers the wider tool set. One scripted model then works through the representative operations the master
prompt asks for, each round checking the previous round's real results before it continues:

``version``, ``list_commands``, ``describe_command``, ``execute``, ``screenshot``, ``set_parameter``,
``check_parameters``, ``undo``/``redo``, ``save``/``open``, and ``running``/``cancel`` — on a disposable design
(the sketch-extrude plate of the other real test, plus a primitive), in the test's own folder.

Headless notes, honestly: ``documents`` needs the desktop app (it errors here on purpose), and ``cancel`` has
nothing to cancel headless because headless calls run to their end; both must still answer, which is what this
checks. Live-app behaviour is the panel run of the report.
"""

import json
import os
import sys
import unittest

import pytest

from support.acp_client import AcpProcess
from support.fake_originshape import sse_message, text, tool_use
from test_acp_e2e import AgentCase

CLI = os.environ.get("SOLIDCRAFT_CLI", "")
pytestmark = pytest.mark.requires_solidcraft


def _tool(name: str, params: dict) -> dict:
    return tool_use(name, params, id="toolu_" + name)


def _results(seen: dict) -> dict:
    """The tool results of the round just answered, by tool id."""
    out = {}
    for block in seen["messages"][-1]["content"]:
        if block.get("type") == "tool_result":
            out[block["tool_use_id"]] = block
    return out


def _json(block: dict) -> dict:
    return json.loads(block["content"][0]["text"])


@unittest.skipUnless(CLI and os.access(CLI, os.X_OK), "set SOLIDCRAFT_CLI to a solidcraft-cli binary to run this")
class AllToolsTest(AgentCase):
    def test_the_representative_operations(self):
        agent: AcpProcess = self.agent()
        self.sign_in(agent)
        design = os.path.join(self.home, "all-tools-design.sc")
        created = agent.new_session([{"name": "solidcraft-app", "command": CLI,
                                      "args": ["mcp", "--headless", "--allow-path", self.home],
                                      "env": []}], cwd=self.home)
        sid = created["result"]["sessionId"]

        failures: list[str] = []

        def round_(check, *blocks):
            """One round: ``check`` reads the round before it and records any mismatch, then the model sends on.
            The check must not raise here — this runs in the fake's HTTP thread, and an exception there reads as a
            dropped connection; the failures are asserted in the test's own thread at the end."""
            def reply(seen: dict):
                try:
                    check(_results(seen))
                except (AssertionError, KeyError, ValueError, TypeError) as e:
                    failures.append(f"{getattr(check, '__name__', check)}: {e}")
                return sse_message([*blocks])
            return reply

        # 1-3. version, the command catalogue, and one command's schema.
        steps = [{"command": "sketch.create", "params": {"plane": "XY"}},
                 {"command": "sketch.rectangle.two_point", "params": {"p0": [0, 0], "p1": [40, 30]}},
                 {"command": "sketch.finish", "params": {}},
                 {"command": "solid.extrude", "params": {"distance": "height", "name": "Plate"}}]

        def checked_version(results: dict) -> None:
            version = _json(results["toolu_version"])
            self.assertIn("mode", version, version)
            self.assertTrue(version.get("version"), version)
            catalogue = _json(results["toolu_list_commands"])
            commands = catalogue.get("commands", catalogue if isinstance(catalogue, list) else [])
            self.assertTrue(commands and all(c.get("id", "").startswith("solid.") for c in commands), catalogue)
            described = _json(results["toolu_describe_command"])
            self.assertIn("distance", json.dumps(described), "solid.extrude's parameters are documented")

        def checked_parameter(results: dict) -> None:
            self.assertEqual(_json(results["toolu_set_parameter"]).get("value"), 10.0)

        def checked_batch(results: dict) -> None:
            self.assertTrue(_json(results["toolu_batch"]).get("ok"))

        def checked_screenshot(results: dict) -> None:
            self.assertEqual(results["toolu_screenshot"]["content"][0]["type"], "image",
                             "the render reaches the model as a picture")

        def checked_measure(want: float):
            def check(results: dict) -> None:
                self.assertAlmostEqual(_json(results["toolu_measure"])["total"]["volume_mm3"], want, places=1)
            return check

        def checked_execute(results: dict) -> None:
            reply = _json(results["toolu_execute"])
            self.assertTrue(reply.get("created_bodies") or reply.get("created"), reply)

        def checked_change(results: dict) -> None:
            reply = _json(results["toolu_set_parameter"])
            self.assertEqual(reply.get("value"), 15.0)
            self.assertGreaterEqual(reply.get("recomputed", 0), 1, "the extrusion rebuilt")

        def checked_trial(results: dict) -> None:
            reply = _json(results["toolu_check_parameters"])
            self.assertTrue(reply.get("restored"), reply)
            self.assertAlmostEqual(reply["measure"]["total"]["volume_mm3"], 40 * 30 * 8 + 1000, places=1)

        def checked_simple(results: dict) -> None:
            for block in results.values():
                self.assertNotIn('"isError"', block["content"][0]["text"][:200])

        def checked_save(results: dict) -> None:
            reply = _json(results["toolu_save"])
            self.assertTrue(reply.get("bytes", 0) > 0 or reply.get("path"), reply)

        def checked_open(results: dict) -> None:
            reply = _json(results["toolu_open"])          # a .sc design: like doc.open; STEP/mesh add "component"
            self.assertEqual(reply.get("errors"), 0, reply)
            self.assertEqual(reply.get("features"), 3, reply)

        def checked_end(results: dict) -> None:
            for name in ("toolu_running", "toolu_cancel"):
                self.assertIn(name, results, f"{name[6:]} answered")

        self.fake.gateway = [
            sse_message([_tool("version", {}), _tool("list_commands", {"prefix": "solid.", "compact": True, "limit": 3}),
                         _tool("describe_command", {"id": "solid.extrude"})]),
            round_(checked_version, _tool("set_parameter", {"name": "height", "expression": "10 mm"})),
            round_(checked_parameter, _tool("batch", {"commands": steps})),
            round_(checked_batch, _tool("screenshot", {})),
            round_(checked_screenshot, _tool("measure", {})),
            round_(checked_measure(12000.0), _tool("execute", {"command": "solid.box",
                                                               "params": {"length": 10, "width": 10, "height": 10},
                                                               "expect": {"volume_mm3": 13000}})),
            round_(checked_execute, _tool("set_parameter", {"name": "height", "expression": "15 mm"})),
            round_(checked_change, _tool("check_parameters", {"set": {"height": "8 mm"}, "report": ["measure"]})),
            round_(checked_trial, _tool("measure", {})),
            round_(checked_measure(19000.0), _tool("undo", {})),
            round_(checked_simple, _tool("measure", {})),
            round_(checked_measure(13000.0), _tool("redo", {})),
            round_(checked_simple, _tool("measure", {})),
            round_(checked_measure(19000.0), _tool("save", {"path": design})),
            round_(checked_save, _tool("open", {"path": design})),
            round_(checked_open, _tool("measure", {})),
            round_(checked_measure(19000.0), _tool("running", {}), _tool("cancel", {})),
            round_(checked_end, text("Every representative operation answered; the design is a 40 x 30 plate whose "
                                     "height follows the 'height' parameter, beside a 10 mm cube.")),
        ]
        answer = agent.request("session/prompt", {"sessionId": sid, "prompt": [
            {"type": "text", "text": "Build a plate 40 x 30 with a 'height' parameter, a 10 mm cube beside it, "
                                     "and check every all-tools operation on the way."}]}, timeout=300)
        self.assertEqual(answer.get("result"), {"stopReason": "end_turn"}, answer)
        self.assertEqual(failures, [], "a representative operation did not answer as expected")

        offered = sorted(t["name"] for t in self.fake.gateway_requests[0].json["tools"])
        for name in ("version", "list_commands", "describe_command", "execute", "set_parameter", "check_parameters",
                     "screenshot", "undo", "redo", "save", "open", "cancel", "running", "documents", "quit_app",
                     "preferences", "agent_cursor", "assistant_list", "assistant_read", "assistant_send",
                     "assistant_stop", "assistant_reset", "assistant_wait", "compare_picture", "export",
                     "new_design", "find_commands", "call_command", "batch", "inspect_design", "measure",
                     "body_topology", "pending", "skill_reference"):
            self.assertIn(name, offered, "SolidCraft's all-tools surface")
        self.assertNotIn("crash_reports", offered, "Oscar keeps the app's own gate out of the model's tools")
        self.assertEqual(len(offered), 34, "35 tools from the server, less crash_reports")

        statuses = {c[0]["title"]: c[-1]["status"] for c in self.cards(agent, sid).values()}
        self.assertTrue(all(s == "completed" for name, s in statuses.items() if not name.endswith("__cancel")),
                        statuses)
        cancel = next(c for c in self.cards(agent, sid).values() if c[0]["title"].endswith("__cancel"))[-1]
        self.assertIn(cancel["status"], ("completed", "failed"), cancel)
        if cancel["status"] == "failed":
            self.assertIn("headless", json.dumps(cancel["content"]).lower(), cancel)
            self.assertIn("cancel", json.dumps(cancel["content"]).lower(), "the error says what it is about")


if __name__ == "__main__":
    sys.exit(unittest.main())
