"""Opt-in: natural-language parameter editing against the REAL SolidCraft binary. Skipped unless
``SOLIDCRAFT_CLI`` names it.

Each scenario builds the same disposable parametric design fresh — a plate whose sketch, holes and fillet all
follow named parameters, the stand-in for "an existing model the user opened" — then answers one
natural-language request the way the doctrine says to: discover (``inspect_design``), interpret against the
current values, change, validate from the change's reply and a measurement, and report; or ask, when the
request is ambiguous. The parameter names, comments and dependencies are read from the design at runtime;
nothing about this plate is built into Oscar.

The model is scripted (the fake gateway), so a green run proves the pipeline and the pattern — the tools, the
replies a model must read (``errors`` names the failing feature), the one-rebuild bulk change, undo/redo,
save/reopen persistence — not the model's own judgement; that is the live panel run.

The ten regression cases of the master prompt: single change, multiple changes, relative change, an
abbreviation, a descriptive name, an ambiguous hole request, a change with dependents, a change that breaks a
feature, undo and redo, and reopening a saved design.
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
pytestmark = pytest.mark.requires_solidcraft

SETUP = [
    {"command": "parameters.add", "params": {"name": "W", "expression": "100 mm", "comment": "Overall width"}},
    {"command": "parameters.add", "params": {"name": "H", "expression": "80 mm", "comment": "Overall height"}},
    {"command": "parameters.add", "params": {"name": "T", "expression": "10 mm", "comment": "Plate thickness"}},
    {"command": "parameters.add", "params": {"name": "eD", "expression": "12 mm", "comment": "Ear hole diameter"}},
    {"command": "parameters.add", "params": {"name": "sD", "expression": "6 mm", "comment": "Small hole diameter"}},
    {"command": "parameters.add", "params": {"name": "hm", "expression": "T / 2",
                                             "comment": "Pocket depth, half the thickness"}},
    {"command": "parameters.add", "params": {"name": "fr", "expression": "5 mm", "comment": "Ear fillet radius"}},
    {"command": "sketch.create", "params": {"plane": "XY", "name": "Plate profile"}},
    {"command": "sketch.rectangle.two_point", "params": {"p0": [0, 0], "p1": ["W", "H"]}},
    {"command": "sketch.circle.center", "params": {"center": ["W / 2", "H / 2"], "diameter": "eD"}},
    {"command": "sketch.circle.center", "params": {"center": ["W / 4", "H / 4"], "diameter": "sD"}},
    {"command": "sketch.finish", "params": {}},
    {"command": "solid.extrude", "params": {"distance": "T", "name": "Plate"}},
    {"command": "solid.fillet", "params": {"edges": [[0, 0, 5]], "radius": "fr", "name": "Corner fillet"}},
]


def plate_volume(W: float, H: float, T: float, eD: float, sD: float, fr: float = 0.0) -> float:
    """The plate minus its two holes and (when the fillet survived) the corner fillet's cut."""
    holes = math.pi * (eD / 2) ** 2 * T + math.pi * (sD / 2) ** 2 * T
    fillet = fr * fr * T * (1 - math.pi / 4) if fr > 0 else 0.0
    return W * H * T - holes - fillet


def _tool(name: str, params: dict) -> dict:
    return tool_use(name, params, id="toolu_" + name)


def _results(seen: dict) -> dict:
    """The tool results of the round just answered, by tool id."""
    return {b.get("tool_use_id", ""): b for b in seen["messages"][-1]["content"]
            if b.get("type") == "tool_result"}


def _json(block: dict) -> dict:
    return json.loads(block["content"][0]["text"])


@unittest.skipUnless(CLI and os.access(CLI, os.X_OK), "set SOLIDCRAFT_CLI to a solidcraft-cli binary to run this")
class ParameterEditingTest(AgentCase):
    def test_the_ten_regression_cases(self):
        agent: AcpProcess = self.agent()
        self.sign_in(agent)
        design = os.path.join(self.home, "parameter-plate.sc")
        failures: list[str] = []
        sessions: dict[str, str] = {}          # request -> sessionId (the final checks read them back)

        def scenario(request: str, rounds: list, final=None) -> None:
            """One fresh session: build the design, run the scripted rounds (each checks the round before it,
            recording mismatches instead of raising — this code runs in the fake's HTTP thread), then ``final``
            reads the session's cards and answer."""
            with self.subTest(request=request):
                created = agent.new_session([{"name": "solidcraft-app", "command": CLI,
                                              "args": ["mcp", "--headless", "--allow-path", self.home],
                                              "env": []}], cwd=self.home)
                sid = created["result"]["sessionId"]
                sessions[request] = sid
                gateway = [sse_message([_tool("batch", {"commands": SETUP})])]
                for step in rounds:
                    if callable(step):
                        def reply(seen: dict, step=step):
                            try:
                                after = step(_results(seen))
                            except (AssertionError, KeyError, ValueError, TypeError) as e:
                                failures.append(f"{request[:40]}: {e}")
                                after = None
                            return after or sse_message([text("Done.")])
                        gateway.append(reply)
                    else:
                        gateway.append(step)
                self.fake.gateway = gateway
                answer = agent.request("session/prompt", {"sessionId": sid, "prompt": [
                    {"type": "text", "text": request}]}, timeout=240)
                self.assertEqual(answer.get("result"), {"stopReason": "end_turn"}, answer)
                if final:
                    try:
                        final(sid)
                    except (AssertionError, KeyError) as e:
                        failures.append(f"{request[:40]} (final): {e}")

        # -- steps: check the round before, then send on --------------------------------------

        def then(check, *blocks):
            """Check the previous round's results, then send these blocks."""
            def step(results: dict):
                check(results)
                return sse_message([*blocks])
            return step

        def saying(check, words):
            """Check the previous round's results, then close with these words (a callable gets the results)."""
            def step(results: dict):
                check(results)
                return sse_message([text(words(results) if callable(words) else words)])
            return step

        def checks(*fns):
            def run(results: dict) -> None:
                for fn in fns:
                    fn(results)
            return run

        # -- readers over one round's tool results --------------------------------------------

        def set_reply(results: dict, name: str) -> dict:
            for block in results.values():
                try:
                    reply = _json(block)
                except (ValueError, TypeError, KeyError, IndexError):
                    continue
                if reply.get("name") == name:
                    return reply
            raise AssertionError(f"no {name} change reply among {list(results)}")

        def volume_of(results: dict) -> float:
            for block in results.values():
                try:
                    reply = _json(block)
                except (ValueError, TypeError, KeyError, IndexError):
                    continue
                if isinstance(reply, dict) and "total" in reply:
                    return reply["total"]["volume_mm3"]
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
                self.assertGreaterEqual(reply.get("recomputed", 0), 1, reply)
            return check

        def expect_params(values: dict, comment_of: dict | None = None):
            def check(results: dict) -> None:
                for block in results.values():
                    try:
                        reply = _json(block)
                    except (ValueError, TypeError, KeyError, IndexError):
                        continue
                    if isinstance(reply, dict) and isinstance(reply.get("params"), list):
                        params = {p["name"]: p for p in reply["params"]}
                        for name, value in values.items():
                            self.assertEqual(params[name]["value"], value, params[name])
                        for name, comment in (comment_of or {}).items():
                            self.assertEqual(params[name].get("comment"), comment, params[name])
                        return
                raise AssertionError("no inspect_design reply")
            return check

        def expect_bulk(changes: dict):
            def check(results: dict) -> None:
                for block in results.values():
                    try:
                        reply = _json(block)
                    except (ValueError, TypeError, KeyError, IndexError):
                        continue
                    if isinstance(reply, dict) and "changed" in reply:
                        self.assertEqual(reply["changed"], changes, reply)
                        self.assertGreaterEqual(reply.get("recomputed", 0), 1, reply)
                        return
                raise AssertionError("no bulk change reply")
            return check

        def expect_failure(name: str, feature: str, words: str):
            def check(results: dict) -> None:
                reply = set_reply(results, name)
                errors = reply.get("errors") or []
                self.assertTrue(errors, reply)
                self.assertEqual(errors[0].get("feature"), feature, errors)
                self.assertIn(words, errors[0].get("error", ""), errors)
            return check

        discover = sse_message([_tool("inspect_design", {"bodies": "names", "sketches": False})])

        # 1. a single parameter change.
        scenario("Increase the plate thickness to 15 mm.", [
            discover,
            sse_message([_tool("set_parameter", {"name": "T", "expression": "15 mm"}),
                         _tool("measure", {"summary": True})]),
            saying(checks(expect_set("T", 15.0), expect_volume(plate_volume(100, 80, 15, 12, 6))),
                   lambda r: f"Plate thickness (T), currently 10 mm — updated to 15 mm; the solid is "
                             f"{volume_of(r):.0f} mm3 and valid."),
        ], lambda sid: self.assertIn("15 mm", agent.text(sid)))

        # 2. several parameters in one request: one change, one rebuild.
        scenario("Make the overall width 200 mm, height 220 mm and thickness 15 mm.", [
            discover,
            sse_message([_tool("call_command", {"id": "parameters.change",
                                                "params": {"changes": {"W": "200 mm", "H": "220 mm",
                                                                       "T": "15 mm"}}}),
                         _tool("measure", {"summary": True})]),
            saying(checks(expect_bulk({"W": 200.0, "H": 220.0, "T": 15.0}),
                          expect_volume(plate_volume(200, 220, 15, 12, 6))),
                   lambda r: f"All three set in one rebuild: W 200, H 220, T 15; {volume_of(r):.0f} mm3."),
        ], lambda sid: self.assertIn("220", agent.text(sid)))

        # 3. a relative change: the model computes 80 + 10 itself.
        scenario("Increase the height by 10 mm.", [
            discover,
            sse_message([_tool("set_parameter", {"name": "H", "expression": "90 mm"}),
                         _tool("measure", {"summary": True})]),
            saying(checks(expect_set("H", 90.0), expect_volume(plate_volume(100, 90, 10, 12, 6))),
                   lambda r: f"80 mm plus 10 is 90 mm — set; {volume_of(r):.0f} mm3."),
        ], lambda sid: self.assertIn("90", agent.text(sid)))

        # 4. a request that uses the abbreviation.
        scenario("Increase eD to 20 mm.", [
            discover,
            sse_message([_tool("set_parameter", {"name": "eD", "expression": "20 mm"}),
                         _tool("measure", {"summary": True})]),
            saying(checks(expect_set("eD", 20.0), expect_volume(plate_volume(100, 80, 10, 20, 6))),
                   lambda r: f"eD (ear hole diameter) 12 -> 20 mm; {volume_of(r):.0f} mm3."),
        ], lambda sid: None)

        # 5. a request that uses the descriptive name: the comment is the display name.
        scenario("Make the ear hole diameter 20 mm.", [
            discover,
            sse_message([_tool("set_parameter", {"name": "eD", "expression": "20 mm"}),
                         _tool("measure", {"summary": True})]),
            saying(checks(expect_set("eD", 20.0), expect_volume(plate_volume(100, 80, 10, 20, 6))),
                   "Ear hole diameter is eD in this design — 12 -> 20 mm."),
        ], lambda sid: self.assertIn("eD", agent.text(sid)))

        # 6. an ambiguous request: two hole parameters match, so one question and no edit.
        request6 = "Increase the hole size."
        scenario(request6, [
            discover,
            sse_message([text("Which hole do you mean: the ear hole (eD, 12 mm) or the small hole (sD, 6 mm)?")]),
        ], lambda sid: None)

        # 7. a change with dependents: T drives the extrude, the fillet and the hm expression.
        scenario("Make the plate thickness 16 mm.", [
            discover,
            sse_message([_tool("set_parameter", {"name": "T", "expression": "16 mm"}),
                         _tool("inspect_design", {"bodies": "names", "sketches": False}),
                         _tool("measure", {"summary": True})]),
            saying(checks(expect_set("T", 16.0), expect_params({"hm": 8.0}),
                          expect_volume(plate_volume(100, 80, 16, 12, 6))),
                   lambda r: f"T is 16 mm; the pocket depth parameter hm follows at 8 mm; {volume_of(r):.0f} mm3."),
        ], lambda sid: self.assertIn("8 mm", agent.text(sid)))

        # 8. a change that breaks a feature: the reply names it, and the model reports a failure.
        scenario("Set the ear fillet radius to 0 mm.", [
            discover,
            sse_message([_tool("set_parameter", {"name": "fr", "expression": "0 mm"}),
                         _tool("measure", {"summary": True})]),
            saying(checks(expect_failure("fr", "Corner fillet", "positive"),
                          expect_volume(plate_volume(100, 80, 10, 12, 6))),
                   "That failed: Corner fillet — the size must be positive and finite. The value is set but "
                   "the feature is broken; undo it or pick a positive radius."),
        ], lambda sid: self.assertIn("Corner fillet", agent.text(sid)))

        # 9. undo and redo around one change.
        scenario("Set the width to 150 mm.", [
            discover,
            sse_message([_tool("set_parameter", {"name": "W", "expression": "150 mm"}),
                         _tool("measure", {"summary": True})]),
            sse_message([_tool("undo", {}), _tool("measure", {"summary": True})]),
            sse_message([_tool("redo", {}), _tool("measure", {"summary": True})]),
            saying(lambda r: None, lambda r: f"Set, undone and redone: {volume_of(r):.0f} mm3 at W 150 mm."),
        ], lambda sid: None)

        # 10. save, reopen (parameters and comments persist), then edit again.
        scenario("Set the thickness to 12 mm, then save and reopen the design.", [
            discover,
            sse_message([_tool("set_parameter", {"name": "T", "expression": "12 mm"}),
                         _tool("save", {"path": design})]),
            sse_message([_tool("open", {"path": design}),
                         _tool("inspect_design", {"bodies": "names", "sketches": False})]),
            then(expect_params({"T": 12.0}, {"T": "Plate thickness"}),
                 _tool("set_parameter", {"name": "W", "expression": "110 mm"}),
                 _tool("measure", {"summary": True})),
            saying(checks(expect_set("W", 110.0), expect_volume(plate_volume(110, 80, 12, 12, 6))),
                   lambda r: f"Reopened with its parameters and comments; still editable: "
                             f"{volume_of(r):.0f} mm3 at W 110 mm."),
        ], lambda sid: self.assertIn("110", agent.text(sid)))

        self.assertEqual(failures, [], "a parameter-editing step did not answer as expected")

        # The ambiguous request edited nothing: its only cards are the design's setup batch and the discovery
        # read — no set_parameter, no parameters.change.
        titles = {c[0]["title"] for c in self.cards(agent, sessions[request6]).values()}
        self.assertEqual(titles, {"mcp__solidcraft-app__batch", "mcp__solidcraft-app__inspect_design"}, titles)
        self.assertIn("eD", agent.text(sessions[request6]))
        self.assertIn("sD", agent.text(sessions[request6]))
        self.assertIn("?", agent.text(sessions[request6]))
        self.assertTrue(os.path.exists(design) and os.path.getsize(design) > 0, "scenario 10 saved the design")


if __name__ == "__main__":
    sys.exit(unittest.main())
