"""End to end: ``python -m oscar_solidcraft`` driven over stdio exactly as SolidCraft 0.26 drives it, against the fake
OriginShape server (OAuth, /v1/me, /v1/models, a gateway that adds the app prompt and expands guides) and a fake
SolidCraft MCP server.

initialize -> session/new while signed out (-32000) -> authenticate (a fake browser approves) -> session/new with the
MCP server -> a prompt with text and a picture -> tool calls (cards, MCP calls, results) -> oscar_guide -> end_turn;
cancel during a tool and during the stream; 402 and other errors (never "auth" in them); the Test button's 20 s;
stdout carries only JSON-RPC; stderr never a token; --version in under a second; a clean exit on EOF and SIGTERM.
"""

import json
import os
import signal
import subprocess
import sys
import threading
import time
import unittest

from oscar_solidcraft.auth import keystore
from oscar_solidcraft.auth.keystore import StoredCredential
from oscar_solidcraft.auth.transport import host_of
from oscar_solidcraft.conversation import count_breakpoints
from support import isolation
from support.acp_client import SYSTEM_NOTE, AcpProcess
from support.fake_originshape import (APP_PROMPT_TEXT, GUARD_TEXT, FakeOriginShape, gateway_error, sse_message,
                                      streamed, text, thinking, tool_use)

SUPPORT = os.path.join(os.path.dirname(__file__), "support")
PNG = "iVBORw0KGgoAAAANSUhEUgAAAAIAAAACCAIAAAD91JpzAAAAFklEQVR4nGP4z8DwHwwYGBiYGJggAgBK9wP9ek8qHwAAAABJRU5ErkJggg=="


class AgentCase(unittest.TestCase):
    def setUp(self):
        self.fake = FakeOriginShape()
        self.addCleanup(self.fake.close)
        self.home = isolation.fresh_dir("e2e_")
        self.mcp_log = os.path.join(self.home, "mcp.jsonl")
        self.browser_log = os.path.join(self.home, "browser.jsonl")
        self.env = {**os.environ, "ORIGINSHAPE_HOME": os.path.join(self.home, "originshape"),
                    "OSCAR_API_URL": self.fake.url, "OSCAR_CREDENTIAL_STORE": "memory",
                    "BROWSER": f"{sys.executable} {os.path.join(SUPPORT, 'fake_browser.py')}",
                    "FAKE_BROWSER_LOG": self.browser_log}
        self.on = f" · on {host_of(self.fake.url)}"   # the label names a server that is not OriginShape's own

    def mcp_entry(self, *extra: str, name: str = "solidcraft-app") -> dict:
        return {"name": name, "command": sys.executable,
                "args": [os.path.join(SUPPORT, "fake_mcp.py"), "--log", self.mcp_log, *extra], "env": []}

    def agent(self) -> AcpProcess:
        agent = AcpProcess(self.env).__enter__()
        self.addCleanup(self.finish, agent)
        return agent

    def finish(self, agent: AcpProcess) -> None:
        """Close like SolidCraft and check the hygiene rules on everything the agent wrote."""
        took = agent.close()
        self.assertLess(took, 1.5, "the agent must be gone well before SolidCraft's SIGTERM at 1.2 s")
        for line in agent.lines:
            message = json.loads(line)   # every stdout line is JSON-RPC
            self.assertEqual(message.get("jsonrpc"), "2.0", line[:200])
        stderr = agent.stderr_text()
        with self.fake.lock:
            secrets = list(self.fake._access) + list(self.fake._refresh) + list(self.fake._codes)
        for secret in secrets:
            self.assertNotIn(secret, stderr)
            self.assertNotIn(secret, "\n".join(agent.lines))
        self.assertNotIn("Traceback", stderr)

    def sign_in(self, agent: AcpProcess) -> None:
        agent.initialize()
        reply = agent.request("authenticate", {"methodId": "originshape"}, timeout=30)
        self.assertEqual(reply.get("result"), {}, reply)

    def seed_stored_sign_in(self) -> None:
        """A sign-in kept in a credential file, as an earlier ``oscar-solidcraft login`` leaves it."""
        path = os.path.join(self.home, "credentials.json")
        self.env.update({"OSCAR_CREDENTIAL_STORE": "file", "OSCAR_CREDENTIAL_FILE": path})
        backend = keystore.FileBackend(path)
        backend.write(keystore.account_name(self.fake.url),
                      StoredCredential("oauth", self.fake.issue_tokens()["refresh_token"], api_url=self.fake.url))

    def cards(self, agent: AcpProcess, session_id: str) -> dict:
        """toolCallId -> every tool_call / tool_call_update for it, in order."""
        out: dict = {}
        for update in agent.updates(session_id):
            if update["sessionUpdate"] in ("tool_call", "tool_call_update"):
                out.setdefault(update["toolCallId"], []).append(update)
        return out


class FullFlowTest(AgentCase):
    def test_sign_in_build_with_tools_and_a_guide(self):
        agent = self.agent()
        init = agent.initialize()["result"]
        self.assertEqual(init["protocolVersion"], 1)
        self.assertEqual(init["agentInfo"], {"name": "oscar-solidcraft", "title": "Oscar", "version": "0.1.1"})
        self.assertEqual(init["agentCapabilities"]["promptCapabilities"],
                         {"image": True, "audio": False, "embeddedContext": True})
        self.assertEqual([m["id"] for m in init["authMethods"]], ["originshape", "originshape-device"])
        self.assertEqual(init["authMethods"][0]["name"], "OriginShape")
        self.assertEqual(init["authMethods"][1]["args"], ["login", "--device"])

        # Signed out: the sign-in box.
        refused = agent.new_session([self.mcp_entry()])
        self.assertEqual(refused["error"]["code"], -32000)
        self.assertFalse(os.path.exists(self.mcp_log), "no MCP server is started for a signed-out session")

        # Sign in with the browser.
        reply = agent.request("authenticate", {"methodId": "originshape"}, timeout=30)
        self.assertEqual(reply.get("result"), {}, reply)
        self.assertIn("Finish signing in in your browser…", agent.labels())
        with open(self.browser_log, encoding="utf-8") as f:
            browsed = json.loads(f.readline())
        self.assertEqual(browsed["callback_status"], 303)
        self.assertEqual(browsed["result_page"], f"{self.fake.url}/device/done?app=solidcraft&result=signed-in")
        agent.wait_for(lambda m: m.get("method") == "_auth/status_update"
                       and m["params"]["authStatus"]["label"] == "ada@example.com · 42.5 credits" + self.on)
        self.assertNotIn("id", agent.notifications("_auth/status_update")[0], "a notification, never a request")
        marker = os.path.join(self.env["ORIGINSHAPE_HOME"], "oscar-solidcraft", "signed-in.json")
        self.assertTrue(os.path.exists(marker))
        grant = next(iter(self.fake.grants.values()))
        self.assertEqual(grant.client_id, "oscar-solidcraft")

        # A session with SolidCraft's tools.
        created = agent.new_session([self.mcp_entry()])["result"]
        sid = created["sessionId"]
        self.assertEqual(created["models"]["currentModelId"], "origin1")
        self.assertEqual([m["modelId"] for m in created["models"]["availableModels"]], ["origin1", "origin1-super"])
        self.assertEqual(created["models"]["availableModels"][1]["name"], "Origin1 Super")
        option = created["configOptions"][0]
        self.assertEqual((option["id"], option["category"], option["type"], option["currentValue"]),
                         ("model", "model", "select", "origin1"))

        batch = tool_use("batch", {"commands": [{"command": "solid.box", "params": {"length": 40}}]}, id="toolu_b1")
        shot = tool_use("screenshot", {}, id="toolu_s1")
        guide = tool_use("oscar_guide", {"name": "fillets"}, id="toolu_g1")
        checks: dict = {}

        def last_round(seen):
            results = {b["tool_use_id"]: b for b in seen["messages"][-1]["content"]}
            checks["guide"] = results["toolu_g1"]["content"][0]["text"]
            return sse_message([text("Done: a 40 x 30 x 20 box.")])

        self.fake.gateway = [
            streamed(sse_message([thinking("Plan: one batch.", "sig-1"), text("Building the box."), batch]),
                     chunk_size=11),
            sse_message([shot, guide]),
            last_round,
        ]
        answer = agent.request("session/prompt", {"sessionId": sid, "prompt": [
            {"type": "text", "text": "Make a 40 x 30 x 20 mm box."},
            {"type": "image", "mimeType": "image/png", "data": PNG}]}, timeout=60)
        self.assertEqual(answer.get("result"), {"stopReason": "end_turn"}, answer)

        # What SolidCraft saw.
        self.assertEqual(agent.text(sid), "Building the box.Done: a 40 x 30 x 20 box.")
        self.assertEqual(agent.text(sid, "agent_thought_chunk"), "Plan: one batch.")
        cards = self.cards(agent, sid)
        self.assertEqual([u.get("status") for u in cards["toolu_b1"]], ["pending", "in_progress", "completed"])
        first = cards["toolu_b1"][0]
        self.assertEqual((first["title"], first["kind"]), ("mcp__solidcraft-app__batch", "edit"))
        self.assertEqual(first["rawInput"], batch["input"])
        result_text = cards["toolu_b1"][-1]["content"][0]["content"]["text"]
        self.assertEqual(json.loads(result_text)["applied"], 1, "the card carries the JSON result as it came")
        self.assertEqual(cards["toolu_s1"][0]["kind"], "read")
        self.assertEqual(cards["toolu_s1"][-1]["content"][0]["content"]["type"], "image")
        self.assertEqual(len(cards["toolu_g1"]), 1)
        self.assertEqual((cards["toolu_g1"][0]["title"], cards["toolu_g1"][0]["kind"], cards["toolu_g1"][0]["status"]),
                         ("oscar_guide: fillets", "read", "completed"))
        order = [u["toolCallId"] for u in agent.updates(sid) if u["sessionUpdate"] == "tool_call"]
        self.assertEqual(order, ["toolu_b1", "toolu_s1", "toolu_g1"], "one after another, in order")

        # What the gateway got.
        requests = [c.json for c in self.fake.gateway_requests]
        self.assertEqual(len(requests), 3)
        first_request = requests[0]
        self.assertEqual((first_request["model"], first_request["max_tokens"], first_request["stream"]),
                         ("origin1", 32000, True))
        self.assertEqual(first_request["thinking"], {"type": "adaptive", "display": "summarized"})
        system = first_request["system"]
        self.assertEqual(system[0]["text"], SYSTEM_NOTE)
        self.assertTrue(system[1]["text"].startswith('Instructions from the MCP server "solidcraft-app":\nFake'))
        self.assertTrue(system[2]["text"].startswith("# How Oscar works as a SolidCraft assistant"),
                        "the doctrine ships with the program")
        self.assertTrue(system[3]["text"].startswith("Context: SolidCraft 0.26.0, through Oscar for SolidCraft 0.1.1"))
        self.assertEqual([("cache_control" in b) for b in system], [False, False, False, True])
        names = [t["name"] for t in first_request["tools"]]
        self.assertNotIn("crash_reports", names)
        self.assertNotIn("oscar_guide", names, "the server adds it")
        self.assertIn("cache_control", first_request["tools"][-1])
        self.assertEqual([b["type"] for b in first_request["messages"][0]["content"]], ["text", "image"])
        for body in requests:
            self.assertLessEqual(count_breakpoints(body), 4)
        second = requests[1]["messages"]
        self.assertEqual(second[1]["content"][0], {"type": "thinking", "thinking": "Plan: one batch.",
                                                   "signature": "sig-1"}, "thinking replayed as received")
        self.assertEqual(second[2]["content"][0]["tool_use_id"], "toolu_b1")
        third = requests[2]["messages"][-1]["content"]
        self.assertEqual(third[1]["content"], [{"type": "text", "text": "Supplied by the OriginShape server."}])
        self.assertEqual(third[0]["content"][0]["type"], "image", "a screenshot reaches the model as a picture")
        self.assertIn("[guide fillets]", checks["guide"], "the server expanded the guide")
        seen = self.fake.gateway_seen[0]
        self.assertEqual([b["text"] for b in seen["system"][:2]], [GUARD_TEXT, APP_PROMPT_TEXT])
        headers = self.fake.gateway_requests[0].headers
        self.assertEqual(headers["x-oscar-client"], "oscar-solidcraft/0.1.1+solidcraft-0.26.0")
        self.assertEqual(headers["x-oscar-session"], sid)
        self.assertRegex(headers["x-oscar-project"], r"^[0-9a-f]{32}$")

        # The label after the turn; then a model switch for the next turn.
        agent.wait_for(lambda m: m.get("method") == "_auth/status_update"
                       and len(agent.notifications("_auth/status_update")) >= 3)
        self.assertEqual(agent.request("session/set_model", {"sessionId": sid, "modelId": "origin1-super"})["result"],
                         {})
        self.assertEqual(agent.request("session/set_model", {"sessionId": sid, "modelId": "gpt-9"})["error"]["code"],
                         -32602)
        options = agent.request("session/set_config_option", {"sessionId": sid, "configId": "model",
                                                              "value": "origin1-super"})["result"]["configOptions"]
        self.assertEqual(options[0]["currentValue"], "origin1-super")
        self.assertEqual(agent.request("session/set_mode", {"sessionId": sid, "modeId": "x"})["result"], {})
        self.fake.gateway = [sse_message([text("Sure.")])]
        agent.request("session/prompt", {"sessionId": sid, "prompt": [{"type": "text", "text": "thanks"}]}, timeout=30)
        self.assertEqual(self.fake.gateway_requests[-1].json["model"], "origin1-super")
        self.assertEqual(agent.request("nothing/here")["error"]["code"], -32601)

        # Sign out.
        self.assertEqual(agent.request("logout")["result"], {})
        self.assertFalse(os.path.exists(marker))
        self.assertEqual(agent.labels()[-1], "Not signed in to OriginShape" + self.on)
        self.assertEqual(agent.new_session()["error"]["code"], -32000)


class CancelTest(AgentCase):
    def test_cancel_during_a_tool_call(self):
        agent = self.agent()
        self.sign_in(agent)
        sid = agent.new_session([self.mcp_entry()])["result"]["sessionId"]
        self.fake.gateway = [sse_message([text("Working."), tool_use("slow", {}, id="toolu_slow")])]
        request_id = agent.request_async("session/prompt", {"sessionId": sid,
                                                            "prompt": [{"type": "text", "text": "go slow"}]})
        agent.wait_for(lambda m: m.get("method") == "session/update"
                       and m["params"]["update"].get("status") == "in_progress", timeout=30)
        time.sleep(0.2)
        start = time.monotonic()
        agent.notify("session/cancel", {"sessionId": sid})
        answer = agent.response(request_id, timeout=10)
        self.assertLess(time.monotonic() - start, 2.0)
        self.assertEqual(answer["result"], {"stopReason": "cancelled"})
        cards = self.cards(agent, sid)
        self.assertEqual(cards["toolu_slow"][-1]["status"], "failed")
        with open(self.mcp_log, encoding="utf-8") as f:
            received = [json.loads(line) for line in f]
        call = next(m for m in received if m.get("method") == "tools/call")
        cancels = [m for m in received if m.get("method") == "notifications/cancelled"]
        self.assertEqual(cancels[0]["params"]["requestId"], call["id"])
        # The next message works: the stopped call got a result, so the history is valid (the fake checks).
        self.fake.gateway = [sse_message([text("Picking up again.")])]
        again = agent.request("session/prompt", {"sessionId": sid, "prompt": [
            {"type": "text", "text": "[The user interrupted your previous step.]\n\nnever mind"}]}, timeout=30)
        self.assertEqual(again.get("result"), {"stopReason": "end_turn"}, again)
        last = self.fake.gateway_requests[-1].json["messages"]
        self.assertEqual(last[-1]["content"][0]["tool_use_id"], "toolu_slow")
        self.assertTrue(last[-1]["content"][0]["is_error"])
        self.assertIn("never mind", last[-1]["content"][-1]["text"])

    def test_cancel_while_the_model_is_streaming(self):
        agent = self.agent()
        self.sign_in(agent)
        sid = agent.new_session()["result"]["sessionId"]
        hang = threading.Event()
        self.addCleanup(hang.set)
        self.fake.gateway = [streamed(sse_message([text("This answer never ends")], stop=False), chunk_size=64,
                                      hang=hang)]
        request_id = agent.request_async("session/prompt", {"sessionId": sid, "prompt": [{"type": "text",
                                                                                          "text": "talk"}]})
        agent.wait_for(lambda m: m.get("method") == "session/update"
                       and m["params"]["update"]["sessionUpdate"] == "agent_message_chunk", timeout=30)
        start = time.monotonic()
        agent.notify("session/cancel", {"sessionId": sid})
        self.assertEqual(agent.response(request_id, timeout=10)["result"], {"stopReason": "cancelled"})
        self.assertLess(time.monotonic() - start, 1.0)
        self.fake.gateway = [sse_message([text("ok")])]
        again = agent.request("session/prompt", {"sessionId": sid, "prompt": [{"type": "text", "text": "hi"}]},
                              timeout=30)
        self.assertEqual(again["result"], {"stopReason": "end_turn"})
        messages = self.fake.gateway_requests[-1].json["messages"]
        self.assertEqual(len(messages), 1, "the stopped request and the new one are one user message")


class ErrorTest(AgentCase):
    def prompt(self, agent, sid):
        return agent.request("session/prompt", {"sessionId": sid, "prompt": [{"type": "text", "text": "make a box"}]},
                             timeout=30)

    def test_account_errors_are_errors_without_auth_in_them(self):
        agent = self.agent()
        self.sign_in(agent)
        sid = agent.new_session()["result"]["sessionId"]
        self.fake.set_account(balance=0.0)
        error = self.prompt(agent, sid)["error"]
        self.assertEqual(error["code"], 402)
        self.assertEqual(error["message"], f"You're out of OriginShape credits. Add more at {self.fake.url}/billing")
        self.assertEqual(agent.text(sid), "", "not a text reply (SolidCraft would say tools weren't used)")
        self.fake.set_account(balance=10.0, status="waitlisted")
        error = self.prompt(agent, sid)["error"]
        self.assertEqual(error["code"], 403)
        self.assertIn(f"{self.fake.url}/waitlist", error["message"])
        self.fake.set_account(status="approved")
        self.fake.gateway = [gateway_error(400, "invalid_request", "Unauthorized OAuth field https://x.example/oauth/")]
        error = self.prompt(agent, sid)["error"]
        self.assertEqual(error["code"], 400)
        for message in (m["error"]["message"] for m in agent.messages if "error" in m and m["error"]["code"] != -32000):
            self.assertNotIn("auth", message.lower(), message)

    def test_a_sign_in_that_ends_asks_to_sign_in_again(self):
        agent = self.agent()
        self.sign_in(agent)
        sid = agent.new_session()["result"]["sessionId"]
        self.fake.gateway = [gateway_error(401, "unauthorized"), gateway_error(401, "unauthorized")]
        error = self.prompt(agent, sid)["error"]
        self.assertEqual((error["code"], error["message"]),
                         (-32000, "Your OriginShape sign-in has ended. Sign in again."))

    def test_the_version_gate(self):
        agent = self.agent()
        self.sign_in(agent)
        sid = agent.new_session()["result"]["sessionId"]
        initial_label = "ada@example.com · 42.5 credits" + self.on
        agent.wait_for(lambda message: message.get("method") == "_auth/status_update"
                       and message["params"]["authStatus"]["label"] == initial_label)
        self.fake.set_client(minimum="0.2.0", latest="0.2.0")
        # /v1/me is cached for 30 s; every turn ends with a fresh read, after which the gate applies.
        self.assertEqual(self.prompt(agent, sid)["result"], {"stopReason": "end_turn"})
        agent.wait_for(lambda m: m.get("method") == "_auth/status_update"
                       and m["params"]["authStatus"]["label"].endswith("· update required" + self.on))
        error = self.prompt(agent, sid)["error"]
        self.assertEqual((error["code"], error["message"]),
                         (426, "This version of Oscar for SolidCraft (0.1.1) is too old. Update it: "
                               "uv tool upgrade oscar-solidcraft"))

    def test_tools_that_fail_to_start(self):
        agent = self.agent()
        self.sign_in(agent)
        created = agent.new_session([self.mcp_entry("--die-on-start")])
        sid = created["result"]["sessionId"]
        self.fake.gateway = [sse_message([text("I can only talk.")])]
        self.assertEqual(self.prompt(agent, sid)["result"], {"stopReason": "end_turn"})
        self.assertTrue(agent.text(sid).startswith("SolidCraft's tools could not be started (solidcraft-app"))
        first = self.fake.gateway_requests[-1].json["messages"][0]["content"][0]["text"]
        self.assertTrue(first.startswith("[Note from Oscar for SolidCraft: SolidCraft's tools could not be started"))

    def test_the_terminal_method_and_unknown_sessions(self):
        agent = self.agent()
        agent.initialize()
        error = agent.request("authenticate", {"methodId": "originshape-device"})["error"]
        self.assertEqual(error["code"], -32000)
        self.assertIn("oscar-solidcraft login --device", error["message"])
        error = agent.request("session/prompt", {"sessionId": "nope", "prompt": []})["error"]
        self.assertEqual(error["code"], -32602)


def without_cache_control(value):
    if isinstance(value, dict):
        return {k: without_cache_control(v) for k, v in value.items() if k != "cache_control"}
    if isinstance(value, list):
        return [without_cache_control(v) for v in value]
    return value


class HistoryTest(AgentCase):
    """Preserved thinking: within a session, ``system`` and ``tools`` never change, and every request's messages
    extend the previous request's unchanged (``cache_control`` aside), except where old pictures are pruned, and
    there all thinking goes too. The fake gateway refuses any request that breaks a thinking block's binding."""

    def test_four_prompts_with_pictures_and_thinking(self):
        agent = self.agent()
        self.sign_in(agent)
        sid = agent.new_session([self.mcp_entry()])["result"]["sessionId"]
        rounds_per_prompt = 3
        for n in range(4):
            self.fake.gateway = [sse_message([thinking(f"look {n}.{r}"), text(f"Looking ({n}.{r})."),
                                              tool_use("screenshot", {"view": f"v{r}"})])
                                 for r in range(rounds_per_prompt)]
            self.fake.gateway.append(sse_message([thinking(f"done {n}"), text(f"Done {n}.")]))
            reply = agent.request("session/prompt", {"sessionId": sid, "prompt": [{"type": "text",
                                                                                   "text": f"look {n}"}]}, timeout=60)
            self.assertEqual(reply.get("result"), {"stopReason": "end_turn"}, reply)
        self.assertEqual(self.fake.counts["thinking_rejected"], 0, "no request broke a thinking block's binding")
        bodies = [json.loads(c.raw) for c in self.fake.gateway_requests]
        self.assertEqual(len(bodies), 4 * (rounds_per_prompt + 1))
        edited = []
        for i in range(1, len(bodies)):
            self.assertEqual(json.dumps(bodies[i]["system"]), json.dumps(bodies[0]["system"]), i)
            self.assertEqual(json.dumps(bodies[i]["tools"]), json.dumps(bodies[0]["tools"]), i)
            before, now = without_cache_control(bodies[i - 1]["messages"]), without_cache_control(bodies[i]["messages"])
            if now[:len(before)] != before:
                edited.append(i)
        prune = 3 * (rounds_per_prompt + 1)   # the 4th prompt's first request: 9 pictures > 6 at the boundary
        self.assertEqual(edited, [prune])
        pruned = bodies[prune]["messages"]
        self.assertEqual(sum(1 for m in pruned for b in m["content"] if b.get("type") in ("thinking",
                                                                                         "redacted_thinking")), 0)
        from oscar_solidcraft.conversation import count_images
        self.assertEqual(count_images(pruned), 3)
        self.assertEqual(count_images(bodies[prune - 1]["messages"]), 9)
        last = bodies[-1]["messages"]
        self.assertEqual(sum(1 for m in last for b in m["content"] if b.get("type") == "thinking"), 3,
                         "after the prune, new thinking binds to the new prefix and is kept again")


class TestButtonTest(AgentCase):
    """SolidCraft's Test: a fresh process, initialize + session/new (mcpServers: []) within one 20 s deadline."""

    def run_test_button(self) -> tuple[dict, float]:
        start = time.monotonic()
        agent = self.agent()
        agent.initialize()
        reply = agent.new_session([])
        return reply, time.monotonic() - start

    def test_signed_out_is_quick_sign_in_needed(self):
        reply, took = self.run_test_button()
        self.assertEqual(reply["error"]["code"], -32000)
        self.assertLess(took, 20)

    def test_signed_in_answers_in_time_even_when_the_model_list_is_slow(self):
        self.seed_stored_sign_in()
        self.fake.delays["/v1/models"] = 6.0   # slower than the agent waits for it
        reply, took = self.run_test_button()
        self.assertIn("sessionId", reply["result"])
        self.assertEqual([m["modelId"] for m in reply["result"]["models"]["availableModels"]],
                         ["origin1", "origin1-super"], "the built-in list stands in")
        self.assertLess(took, 12)
        self.assertEqual(self.fake.counts["token:refresh_token"], 1, "the stored sign-in was renewed once")


class ProcessTest(AgentCase):
    def test_version_is_quick_and_offline(self):
        start = time.monotonic()
        out = subprocess.run([sys.executable, "-m", "oscar_solidcraft", "--version"], capture_output=True, text=True,
                             env={**self.env, "OSCAR_API_URL": "http://127.0.0.1:9"}, timeout=10)
        self.assertLess(time.monotonic() - start, 1.0)
        self.assertEqual((out.returncode, out.stdout, out.stderr), (0, "oscar-solidcraft 0.1.1\n", ""))
        self.assertEqual(self.fake.calls, [])

    def test_sigterm_ends_it_with_its_tool_servers(self):
        agent = AcpProcess(self.env).__enter__()
        self.seed_stored_sign_in()
        agent.close()
        agent = AcpProcess(self.env).__enter__()
        agent.initialize()
        agent.new_session([self.mcp_entry()])
        start = time.monotonic()
        agent.proc.send_signal(signal.SIGTERM)
        agent.proc.wait(5)
        self.assertLess(time.monotonic() - start, 1.5)
        with open(self.mcp_log, encoding="utf-8") as f:
            self.assertIn("initialize", f.read())
        agent.close()


if __name__ == "__main__":
    unittest.main()
