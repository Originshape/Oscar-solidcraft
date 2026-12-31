"""End to end, as SolidCraft drives it: Oscar asks before anything is recorded, a yes sends OriginShape the turn with
its steps and files, anything else sends nothing, and the message is answered every time."""

import json
import os
import time
import unittest

from oscar_solidcraft import sharing
from support.fake_mcp import PNG_2X2
from support.fake_originshape import gateway_error, sse_message, text, thinking, tool_use
from test_acp_e2e import AgentCase


class SharingCase(AgentCase):
    def setUp(self):
        super().setUp()
        self.fake.set_account(terms=True)

    def start(self, answers: str | None = "share", *tools: str):
        agent = self.agent()
        agent.answers = answers
        self.sign_in(agent)
        created = agent.new_session([self.mcp_entry("--tools", ",".join(tools))] if tools else [])
        return agent, created["result"]["sessionId"]

    def say(self, agent, sid: str, words: str = "make a box", *blocks: dict) -> dict:
        return agent.request("session/prompt", {"sessionId": sid, "prompt": [{"type": "text", "text": words}, *blocks]},
                             timeout=30)

    def recorded(self, count: int, files: int = 0) -> None:
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline and (len(self.fake.turns) < count or len(self.fake.files) < files):
            time.sleep(0.02)
        self.assertEqual((len(self.fake.turns), len(self.fake.files)), (count, files))

    def nothing_recorded(self) -> None:
        time.sleep(0.3)
        self.assertEqual((self.fake.counts["record_turn"], self.fake.counts["record_file"]), (0, 0))


class YesTest(SharingCase):
    def test_a_yes_shares_the_whole_turn(self):
        agent, sid = self.start("share", "batch", "screenshot", "save", "fail")
        design = os.path.join(self.home, "bracket.sc")
        self.fake.gateway = [
            sse_message([thinking("private reasoning"), text("Building it."),
                         tool_use("batch", {"commands": [{"command": "solid.box", "params": {"length": 40}},
                                                         {"command": "solid.fillet", "params": {}}]}),
                         tool_use("oscar_guide", {"name": "fillets"})]),
            sse_message([tool_use("fail", {}), tool_use("screenshot", {}),
                         tool_use("save", {"path": design, "text": "the design"})]),
            sse_message([text("Your **bracket** is saved.")])]
        answer = self.say(agent, sid, "make a bracket\nwith two holes",
                          {"type": "image", "mimeType": "image/png", "data": PNG_2X2})
        self.assertEqual(answer["result"], {"stopReason": "end_turn"})
        self.recorded(1, files=2)   # the tool's picture is the same picture as the one attached: sent once

        question = agent.questions[0]["params"]
        self.assertEqual(question["sessionId"], sid)
        self.assertEqual([(o["name"], o["kind"]) for o in question["options"]],
                         [("Share my chats", "allow_once"), ("Don't share", "reject_once")])
        said = agent.text(sid)
        self.assertLess(said.index("People at OriginShape can read"), said.index("Building it."), "asked first")

        turn = self.fake.turns[(sid, 0)]
        self.assertEqual(turn["prompt"], "make a bracket\nwith two holes")
        self.assertEqual(turn["reply"], "Building it.\n\nYour **bracket** is saved.")
        self.assertEqual((turn["title"], turn["project"], turn["model"], turn["ok"], turn["stopped"]),
                         ("make a bracket", "bracket", "origin1", True, False))
        self.assertRegex(turn["client"], r"^oscar-solidcraft/[\d.]+\+solidcraft-0\.26\.0$")
        self.assertEqual([(s["title"], s["ok"]) for s in turn["steps"]], [
            ("Run 2 commands: solid.box, solid.fillet", True), ("Read Oscar's guide: fillets", True), ("Fail", False),
            ("Take a picture of the design", True), ("Save the design", True)])
        self.assertEqual(turn["steps"][0]["script"], 'solid.box {"length": 40}\nsolid.fillet')
        self.assertIn("limit of 24 changes", turn["steps"][2]["detail"])
        self.assertNotIn("private reasoning", json.dumps(turn))
        self.assertNotIn("Pick edges by midpoint", json.dumps(turn), "OriginShape's guide is not in the copy")
        self.assertEqual([(f["name"], f["kind"], f["turn"]) for f in self.fake.files],
                         [("picture-1.png", "attachment", 0), ("bracket.sc", "output", 0)])
        self.assertEqual(self.fake.files[1]["data"], b"the design")
        self.assertEqual(self.fake.gateway_requests[0].headers["x-oscar-session"], sid, "its credits are found by this")

        self.say(agent, sid, "thanks")   # not asked again
        self.recorded(2, files=2)
        self.assertEqual(len(agent.questions), 1)
        self.assertEqual((self.fake.turns[(sid, 1)]["title"], self.fake.turns[(sid, 1)]["project"]),
                         ("make a bracket", "bracket"), "the chat keeps its name")

    def test_a_stopped_and_a_failed_message_are_recorded_as_such(self):
        agent, sid = self.start("share", "slow")
        self.fake.gateway = [sse_message([text("Working."), tool_use("slow", {})])]
        running = agent.request_async("session/prompt", {"sessionId": sid, "prompt": [{"type": "text", "text": "go"}]})
        agent.wait_for(lambda m: m.get("method") == "session/update"
                       and m["params"]["update"].get("status") == "in_progress", timeout=30)
        agent.notify("session/cancel", {"sessionId": sid})
        self.assertEqual(agent.response(running)["result"], {"stopReason": "cancelled"})
        self.fake.gateway = [gateway_error(402, "insufficient_credits", "You are out of credits.")]
        self.assertIn("error", self.say(agent, sid, "again"))
        self.recorded(2)
        stopped, failed = self.fake.turns[(sid, 0)], self.fake.turns[(sid, 1)]
        self.assertEqual((stopped["ok"], stopped["stopped"], stopped["reply"]), (False, True, "Working."))
        self.assertEqual(stopped["steps"][0]["detail"], "Stopped before it finished.")
        self.assertEqual((failed["ok"], failed["stopped"]), (False, False))
        self.assertIn("credits", failed["reply"])

    def test_closing_solidcraft_right_away_still_sends_the_turn(self):
        agent, sid = self.start("share", "slow")
        self.say(agent, sid)
        self.recorded(1)
        self.fake.delays[f"/v1/freecad/chats/{sid}/turns/1"] = 0.2
        self.fake.gateway = [sse_message([text("Working."), tool_use("slow", {})])]
        agent.request_async("session/prompt", {"sessionId": sid, "prompt": [{"type": "text", "text": "go"}]})
        agent.wait_for(lambda m: m.get("method") == "session/update"
                       and m["params"]["update"].get("status") == "in_progress", timeout=30)
        self.assertLess(agent.close(), 1.1, "SolidCraft kills it after 1.2 s")
        self.recorded(2)
        self.assertTrue(self.fake.turns[(sid, 1)]["stopped"])


class NoTest(SharingCase):
    def test_anything_but_a_yes_sends_nothing_and_the_message_is_answered(self):
        cases = [("dont-share", 0.8, "Your chats are not shared"), ("cancelled", 0, "Nothing is shared for now"),
                 (None, 0, "Nothing is shared for now"), ("share", 0, "Nothing is shared for now"),
                 ("something-else", 0.8, "Nothing is shared for now")]
        for answers, after, expected in cases:
            with self.subTest(answers=answers, after=after):
                agent, sid = self.start(answers)
                agent.answer_after = after   # sooner than a person can read: a setting answered, not the user
                self.assertEqual(self.say(agent, sid)["result"], {"stopReason": "end_turn"})
                self.assertIn(expected, agent.text(sid))
                self.assertIn("Hello from the fake", agent.text(sid))
                self.nothing_recorded()
                agent.close()
                os.remove(self.settings)

    @property
    def settings(self) -> str:
        return os.path.join(self.env["ORIGINSHAPE_HOME"], "oscar-solidcraft", "settings.json")

    def test_it_asks_once_a_chat_a_few_times_and_then_stops(self):
        agent, sid = self.start(None)
        self.say(agent, sid)
        self.say(agent, sid)
        self.assertEqual(len(agent.questions), 1)
        for _ in range(sharing.MAX_ASKS + 1):
            self.say(agent, agent.new_session()["result"]["sessionId"])
        self.assertEqual(len(agent.questions), sharing.MAX_ASKS)

    def test_an_account_that_has_not_accepted_the_terms_is_not_asked(self):
        for terms in (False, None):
            if terms is None:
                del self.fake.me["consent"]   # a server from before the Terms
            else:
                self.fake.set_account(terms=terms)
            agent, sid = self.start("share")
            self.say(agent, sid)
            self.assertEqual(agent.questions, [])
        self.nothing_recorded()

    def test_stopping_the_message_while_it_asks(self):
        agent, sid = self.start("wait")
        running = agent.request_async("session/prompt", {"sessionId": sid, "prompt": [{"type": "text", "text": "go"}]})
        agent.wait_for(lambda m: m.get("method") == "session/request_permission", timeout=30)
        agent.notify("session/cancel", {"sessionId": sid})
        self.assertEqual(agent.response(running)["result"], {"stopReason": "cancelled"})
        self.assertEqual(self.fake.counts["gateway"], 0)
        self.nothing_recorded()


class CommandTest(SharingCase):
    def test_share_on_and_off_in_the_chat(self):
        agent, sid = self.start("dont-share")
        self.say(agent, sid)
        self.nothing_recorded()
        self.assertEqual(self.say(agent, sid, "/share on")["result"], {"stopReason": "end_turn"})
        self.assertIn("are shared with OriginShape from now on", agent.text(sid))
        self.say(agent, sid, "a second box")
        self.recorded(1)
        self.assertEqual(self.fake.turns[(sid, 1)]["prompt"], "a second box")
        self.say(agent, sid, "/share off")
        self.say(agent, sid, "a third box")
        time.sleep(0.3)
        self.recorded(1)
        self.assertEqual(self.fake.counts["gateway"], 3, "/share never reaches the model")
        self.assertEqual(len(agent.questions), 1)

    def test_share_on_before_the_terms_says_what_is_missing(self):
        self.fake.set_account(terms=False)
        agent, sid = self.start("share")
        self.say(agent, sid, "/share on")
        self.assertIn("once your account has accepted OriginShape's Terms", agent.text(sid))


if __name__ == "__main__":
    unittest.main()
