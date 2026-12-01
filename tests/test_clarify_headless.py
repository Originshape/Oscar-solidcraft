"""Opt-in: clarification, units and feature classification against the REAL SolidCraft binary. Skipped unless
``SOLIDCRAFT_CLI`` names it (and the audit's box.stl fixture exists).

The clarification mechanics are conversational — a question ends the turn, the user's next message answers it,
the design and the history persist between turns — so these scenarios run one or more natural-language requests
per session and check what a doctrine-following model does: ask with choices (and edit nothing), take a custom
free-text answer and resume, reject an invalid answer, ask one question at a time; pass unit expressions
through ("2 in", "20 cm") without rescaling; import with source units; change display units without touching
the physical size; and classify holes from the evidence (through vs blind, counterbores from coaxial faces).

The model is scripted (the fake gateway); the pipeline and the pattern are what a green run proves — the
model's own language judgement is the live panel run.
"""

import json
import math
import os
import sys
import unittest

import pytest

from support.acp_client import AcpProcess
from support.fake_originshape import sse_message, text, tool_use
from test_acp_e2e import AgentCase

CLI = os.environ.get("SOLIDCRAFT_CLI", "")
BOX = r"D:\tmp\master-audit-20261201\box.stl"          # the audit's 30 x 20 x 10 mm fixture
pytestmark = pytest.mark.requires_solidcraft

# The shared plate: parameters with descriptive comments, two hole diameters (the ambiguity pair).
PLATE = [
    {"command": "parameters.add", "params": {"name": "W", "expression": "100 mm", "comment": "Overall width"}},
    {"command": "parameters.add", "params": {"name": "H", "expression": "80 mm", "comment": "Overall height"}},
    {"command": "parameters.add", "params": {"name": "T", "expression": "10 mm", "comment": "Plate thickness"}},
    {"command": "parameters.add", "params": {"name": "eD", "expression": "12 mm", "comment": "Ear hole diameter"}},
    {"command": "parameters.add", "params": {"name": "sD", "expression": "6 mm", "comment": "Small hole diameter"}},
    {"command": "sketch.create", "params": {"plane": "XY", "name": "Plate profile"}},
    {"command": "sketch.rectangle.two_point", "params": {"p0": [0, 0], "p1": ["W", "H"]}},
    {"command": "sketch.circle.center", "params": {"center": ["W / 2", "H / 2"], "diameter": "eD"}},
    {"command": "sketch.circle.center", "params": {"center": ["W / 4", "H / 4"], "diameter": "sD"}},
    {"command": "sketch.finish", "params": {}},
    {"command": "solid.extrude", "params": {"distance": "T", "name": "Plate"}},
]

# A plate with one through hole and one blind hole (the classification evidence).
HOLES_PLATE = [
    {"command": "sketch.create", "params": {"plane": "XY"}},
    {"command": "sketch.rectangle.two_point", "params": {"p0": [0, 0], "p1": [80, 60]}},
    {"command": "sketch.finish", "params": {}},
    {"command": "solid.extrude", "params": {"distance": 12, "name": "Plate"}},
    {"command": "solid.hole", "params": {"position": [20, 30, 12], "diameter": 8, "through": True, "name": "Through hole"}},
    {"command": "solid.hole", "params": {"position": [40, 30, 12], "diameter": 8, "depth": 5, "name": "Blind hole"}},
]

# A plate with a standards counterbore (clearance M6, socket head): shaft and recess, coaxial.
CBORE_PLATE = [
    {"command": "sketch.create", "params": {"plane": "XY"}},
    {"command": "sketch.rectangle.two_point", "params": {"p0": [0, 0], "p1": [80, 60]}},
    {"command": "sketch.finish", "params": {}},
    {"command": "solid.extrude", "params": {"distance": 12, "name": "Plate"}},
    {"command": "solid.hole", "params": {"position": [40, 30, 12], "clearance": "M6", "head": "ISO 4762",
                                         "name": "Counterbore hole"}},
]


def plate_volume(W: float, H: float, T: float, eD: float, sD: float) -> float:
    return W * H * T - math.pi * (eD / 2) ** 2 * T - math.pi * (sD / 2) ** 2 * T


def _tool(name: str, params: dict) -> dict:
    return tool_use(name, params, id="toolu_" + name)


def _results(seen: dict) -> dict:
    return {b.get("tool_use_id", ""): b for b in seen["messages"][-1]["content"]
            if b.get("type") == "tool_result"}


def _json(block: dict) -> dict:
    return json.loads(block["content"][0]["text"])


@unittest.skipUnless(CLI and os.access(CLI, os.X_OK), "set SOLIDCRAFT_CLI to a solidcraft-cli binary to run this")
@unittest.skipUnless(os.path.exists(BOX), "the audit's box.stl fixture must exist (D:/tmp/master-audit-20261201)")
class ClarifyTest(AgentCase):
    def test_the_clarification_unit_and_classification_scenarios(self):
        agent: AcpProcess = self.agent()
        self.sign_in(agent)
        failures: list[str] = []
        sessions: dict[str, str] = {}

        def cook(name: str, rounds: list) -> list:
            """The gateway script for one prompt: static messages as they are; callables wrapped so a failing
            check is recorded (this runs in the fake's HTTP thread) and the turn continues."""
            out = []
            for step in rounds:
                if not callable(step):
                    out.append(step)
                    continue

                def reply(seen: dict, step=step):
                    try:
                        after = step(_results(seen))
                    except (AssertionError, KeyError, ValueError, TypeError) as e:
                        failures.append(f"{name}: {e}")
                        after = None
                    return after or sse_message([text("Done.")])
                out.append(reply)
            return out

        def scenario(name: str, setup: list, prompts: list, final=None) -> None:
            """One session; each prompt is (user text, rounds). The design is built from ``setup`` during the
            first prompt; later prompts continue the same conversation and design."""
            with self.subTest(name=name):
                created = agent.new_session([{"name": "solidcraft-app", "command": CLI,
                                              "args": ["mcp", "--headless", "--allow-path", self.home],
                                              "env": []}], cwd=self.home)
                sid = created["result"]["sessionId"]
                sessions[name] = sid
                for index, (prompt, rounds) in enumerate(prompts):
                    gateway = cook(name, rounds)
                    if index == 0 and setup:
                        gateway.insert(0, sse_message([_tool("batch", {"commands": setup})]))
                    self.fake.gateway = gateway
                    answer = agent.request("session/prompt", {"sessionId": sid, "prompt": [
                        {"type": "text", "text": prompt}]}, timeout=240)
                    self.assertEqual(answer.get("result"), {"stopReason": "end_turn"}, answer)
                if final:
                    try:
                        final(sid)
                    except (AssertionError, KeyError) as e:
                        failures.append(f"{name} (final): {e}")

        # -- readers ---------------------------------------------------------------------

        def set_reply(results: dict, name: str) -> dict:
            for block in results.values():
                try:
                    reply = _json(block)
                except (ValueError, TypeError, KeyError, IndexError):
                    continue
                if reply.get("name") == name:
                    return reply
            raise AssertionError(f"no {name} change reply")

        def volume_of(results: dict) -> float:
            for block in results.values():
                try:
                    reply = _json(block)
                except (ValueError, TypeError, KeyError, IndexError):
                    continue
                if isinstance(reply, dict) and "total" in reply:
                    return reply["total"]["volume_mm3"]
            raise AssertionError("no measure reply")

        def bbox_of(results: dict) -> dict:
            for block in results.values():
                try:
                    reply = _json(block)
                except (ValueError, TypeError, KeyError, IndexError):
                    continue
                if isinstance(reply, dict) and "bodies" in reply:
                    return reply["bodies"][0]["bbox"]
            raise AssertionError("no measure reply")

        def expect_volume(want: float):
            def check(results: dict) -> None:
                got = volume_of(results)
                self.assertLessEqual(abs(got - want), max(0.5, want * 0.001), f"{got} vs {want}")
            return check

        def expect_set(name: str, value: float):
            def check(results: dict) -> None:
                reply = set_reply(results, name)
                self.assertEqual(reply.get("value"), value, reply)
            return check

        discover = sse_message([_tool("inspect_design", {"bodies": "names", "sketches": False})])
        question = ("Which hole do you mean: the ear hole (eD, 12 mm) or the small hole (sD, 6 mm)? "
                    "Or tell me the diameter you want.")

        # A1. a question with choices and a custom line — and nothing edited.
        scenario("A1 multiple choice", PLATE, [
            ("Increase the hole diameter.", [discover, sse_message([text(question)])]),
        ])

        # A2. a custom free-text answer, resuming the same design and conversation.
        scenario("A2 custom answer", PLATE, [
            ("Increase the hole diameter.", [discover, sse_message([text(question)])]),
            ("Make the ear hole 14 mm.", [
                sse_message([_tool("set_parameter", {"name": "eD", "expression": "14 mm"}),
                             _tool("measure", {"summary": True})]),
                lambda r: (expect_set("eD", 14.0)(r), expect_volume(plate_volume(100, 80, 10, 14, 6))(r))
                and None or sse_message([text(f"The ear hole, eD, set to 14 mm; {volume_of(r):.0f} mm3.")]),
            ]),
        ])

        # A3. an invalid answer: validated, nothing applied, asked again.
        scenario("A3 invalid answer", PLATE, [
            ("Increase the hole diameter.", [discover, sse_message([text(question)])]),
            ("Make it banana.", [
                sse_message([text("\"banana\" is not a size. Which hole — the ear hole (eD, 12 mm) or the small "
                                  "hole (sD, 6 mm) — and what diameter?")]),
            ]),
        ])

        # A4. two unknowns, one question at a time (about the holes, not the thickness).
        scenario("A4 one question at a time", PLATE, [
            ("Make the holes bigger and the plate thinner.", [
                discover,
                sse_message([text("By how much should the holes grow — and which ones: the ear hole (eD, 12 mm) "
                                  "or the small hole (sD, 6 mm)? Or tell me both diameters.")]),
            ]),
        ])

        # B1. inches: the expression carries the unit, the engine converts.
        scenario("B1 two inches thick", PLATE, [
            ("Make the plate 2 inches thick.", [
                discover,
                sse_message([_tool("set_parameter", {"name": "T", "expression": "2 in"}),
                             _tool("measure", {"summary": True})]),
                lambda r: (expect_set("T", 50.8)(r), expect_volume(plate_volume(100, 80, 50.8, 12, 6))(r))
                and None or sse_message([text(f"2 in is 50.8 mm; the plate is now {volume_of(r):.0f} mm3.")]),
            ]),
        ])

        # B2. centimetres.
        scenario("B2 twenty centimetres wide", PLATE, [
            ("Set the overall width to 20 cm.", [
                discover,
                sse_message([_tool("set_parameter", {"name": "W", "expression": "20 cm"}),
                             _tool("measure", {"summary": True})]),
                lambda r: (expect_set("W", 200.0)(r),
                           self.assertLessEqual(abs(bbox_of(r)["max"][0] - 200.0), 0.01))
                and None or sse_message([text("20 cm is 200 mm; the plate is 200 mm wide.")]),
            ]),
        ])

        # B3. a source file's own units: the same STL in centimetres.
        scenario("B3 import in centimetres", [], [
            ("Import D:\\tmp\\master-audit-20261201\\box.stl — the scan is in centimetres.", [
                sse_message([_tool("call_command", {"id": "file.insert_mesh",
                                                     "params": {"path": BOX, "units": "cm", "origin": True}}),
                             _tool("measure", {"summary": True})]),
                lambda r: (self.assertLessEqual(abs(bbox_of(r)["max"][0] - 300.0), 0.01, bbox_of(r)),
                           self.assertLessEqual(abs(volume_of(r) - 6_000_000.0), 6000.0))
                and None or sse_message([text("Imported as centimetres: 300 x 200 x 100 mm.")]),
            ]),
        ])

        # B4. display units change nothing physical.
        scenario("B4 display units", PLATE, [
            ("Show the dimensions in inches.", [
                sse_message([_tool("measure", {"summary": True})]),
                sse_message([_tool("call_command", {"id": "document.units", "params": {"units": "in"}}),
                             _tool("measure", {"summary": True})]),
                lambda r: (self.assertLessEqual(abs(volume_of(r) - plate_volume(100, 80, 10, 12, 6)), 1.0,
                                                "the physical size did not change"),
                           self.assertLessEqual(abs(bbox_of(r)["max"][0] - 100.0), 0.01, bbox_of(r)))
                and None or sse_message([text("Displayed in inches now; the size itself is unchanged "
                                              f"({volume_of(r):.0f} mm3).")]),
            ]),
        ])

        # D1. through vs blind, from the hole stacks' depths.
        def checked_stacks(results: dict) -> None:
            for block in results.values():
                try:
                    reply = _json(block)
                except (ValueError, TypeError, KeyError, IndexError):
                    continue
                if isinstance(reply, dict) and "lone" in reply:
                    by_at = {tuple(h["at"]): h for h in reply["lone"]}
                    self.assertEqual(by_at[(20.0, 30.0, 12.0)]["depth_mm"], 12.0, "the through hole")
                    self.assertEqual(by_at[(40.0, 30.0, 12.0)]["depth_mm"], 5.0, "the blind hole")
                    return
            raise AssertionError("no hole_stacks reply")

        scenario("D1 through or blind", HOLES_PLATE, [
            ("Which of these holes go all the way through?", [
                sse_message([_tool("call_command", {"id": "inspect.hole_stacks", "params": {}})]),
                lambda r: (checked_stacks(r)) and None
                or sse_message([text("The hole at (20, 30) is 12 mm deep — the plate's full thickness — so it "
                                     "goes through; the one at (40, 30) is 5 mm deep, blind.")]),
            ]),
        ])

        # D2. a counterbore, read from coaxial cylindrical faces.
        def checked_counterbore(results: dict) -> None:
            for block in results.values():
                try:
                    reply = _json(block)
                except (ValueError, TypeError, KeyError, IndexError):
                    continue
                if isinstance(reply, dict) and "faces" in reply:
                    cylinders = [f["cylinder"]["radius"] for f in reply["faces"] if f.get("cylinder")]
                    self.assertGreaterEqual(len(cylinders), 2, cylinders)
                    self.assertGreater(max(cylinders) / min(cylinders), 1.3, "two coaxial, different radii")
                    return
            raise AssertionError("no model.faces reply")

        scenario("D2 counterbore", CBORE_PLATE, [
            ("Does this hole have a counterbore?", [
                sse_message([_tool("call_command", {"id": "model.faces", "params": {"body": "Body1"}})]),
                lambda r: (checked_counterbore(r)) and None
                or sse_message([text("Yes: two coaxial cylindrical faces of different radii — a shaft with a "
                                     "wider recess above it, a counterbore.")]),
            ]),
        ])

        self.assertEqual(failures, [], "a clarification, unit or classification step did not answer as expected")

        # The question scenarios edited nothing: their cards are the setup batch and reads only.
        for name in ("A1 multiple choice", "A3 invalid answer", "A4 one question at a time"):
            titles = {c[0]["title"] for c in self.cards(agent, sessions[name]).values()}
            self.assertEqual(titles, {"mcp__solidcraft-app__batch", "mcp__solidcraft-app__inspect_design"}, titles)
        # The classification scenarios inspected without editing.
        for name in ("D1 through or blind", "D2 counterbore"):
            titles = {c[0]["title"] for c in self.cards(agent, sessions[name]).values()}
            self.assertIn("mcp__solidcraft-app__call_command", titles)
            self.assertNotIn("mcp__solidcraft-app__set_parameter", titles)
        # The custom-answer session really did edit, and its answer text carries the applied value.
        self.assertIn("14 mm", agent.text(sessions["A2 custom answer"]))
        # The questions present the choices and a custom line.
        for name in ("A1 multiple choice", "A3 invalid answer", "A4 one question at a time"):
            words = agent.text(sessions[name]).lower()
            self.assertIn("ear hole", words)
            self.assertIn("small hole", words)
            self.assertIn("or tell me", words)
        # The one-question-at-a-time turn asks about the holes first, not everything at once.
        self.assertNotIn("thin", agent.text(sessions["A4 one question at a time"]).lower())


if __name__ == "__main__":
    sys.exit(unittest.main())
