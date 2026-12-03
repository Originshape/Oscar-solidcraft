"""acp: the heartbeat. While a chat is open, the agent uses its sign-in every ``HEARTBEAT_S`` (``GET /v1/me``), so
OriginShape's website shows SolidCraft as running; the label is sent again only when it changed. Nothing is asked
before a chat is open, once signed out, or after stdin closes; a failed call doesn't end it.

In process, against the fake OriginShape server, with the agent's own ``run`` loop and a 50 ms beat."""

import asyncio
import json
import os
import platform
import unittest
from unittest import mock

from oscar_solidcraft import acp, status
from oscar_solidcraft.acp import Agent, Session
from oscar_solidcraft.auth import account, discovery, keystore, session as auth_session
from oscar_solidcraft.auth.transport import TokenSet, host_of
from support.acp_client import INITIALIZE
from support.fake_originshape import FakeOriginShape

BEAT = 0.05


class QueueTransport:
    """SolidCraft's end of the pipe: lines put in ``incoming`` are what the agent reads (None closes stdin), and what
    it writes is kept decoded in ``sent``."""

    def __init__(self):
        self.incoming: asyncio.Queue = asyncio.Queue()
        self.sent: list[dict] = []

    async def read_line(self):
        return await self.incoming.get()

    async def write_line(self, data: bytes) -> None:
        self.sent.append(json.loads(data))

    async def close(self) -> None:
        pass

    async def request(self, request_id: int, method: str, params: dict) -> dict:
        line = json.dumps({"jsonrpc": "2.0", "id": request_id, "method": method, "params": params})
        self.incoming.put_nowait(line.encode() + b"\n")
        for _ in range(200):
            reply = next((m for m in self.sent if m.get("id") == request_id and "method" not in m), None)
            if reply is not None:
                return reply
            await asyncio.sleep(0.05)
        raise TimeoutError(f"no answer to {method}")

    def labels(self) -> list[str]:
        return [m["params"]["authStatus"]["label"] for m in self.sent if m.get("method") == "_auth/status_update"]


class HeartbeatTest(unittest.TestCase):
    def setUp(self):
        self.fake = FakeOriginShape()
        self.addCleanup(self.fake.close)
        for reset in (discovery.clear_cache, auth_session.reset_sessions, keystore.reset_memory,
                      account.clear_model_cache):
            reset()
            self.addCleanup(reset)
        for patcher in (mock.patch.dict(os.environ, {"OSCAR_API_URL": self.fake.url}),
                        mock.patch.object(acp, "HEARTBEAT_S", BEAT)):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.on = f" · on {host_of(self.fake.url)}"
        data = self.fake.issue_tokens()
        auth_session.get_session(self.fake.url).complete_sign_in(TokenSet(data["access_token"], data["refresh_token"]))

    def me_calls(self) -> int:
        return len(self.fake.calls_to("/v1/me"))

    async def wait_for(self, check, beats: int = 40) -> None:
        for _ in range(beats):
            if check():
                return
            await asyncio.sleep(BEAT)
        self.fail("the condition never held")

    def run_agent(self, script) -> tuple:
        """Run the agent until ``script(transport)`` returns, then close its stdin like SolidCraft. Returns what the
        script returned, and the ``/v1/me`` calls made from just after the agent stopped to 10 beats later."""
        async def main():
            transport = QueueTransport()
            running = asyncio.get_running_loop().create_task(Agent(transport).run())
            try:
                result = await script(transport)
            finally:
                transport.incoming.put_nowait(None)
                await asyncio.wait_for(running, 5)
            await asyncio.sleep(BEAT * 2)   # a call already on its way may still land
            stopped = self.me_calls()
            await asyncio.sleep(BEAT * 10)
            return result, self.me_calls() - stopped

        return asyncio.run(main())

    def test_an_open_chat_keeps_using_the_sign_in(self):
        label = "ada@example.com · 42.5 credits" + self.on

        async def script(transport):
            await transport.request(1, "initialize", INITIALIZE)
            await asyncio.sleep(BEAT * 6)
            before_chat = self.me_calls()
            reply = await transport.request(2, "session/new", {"cwd": "/tmp", "mcpServers": []})
            self.assertIn("sessionId", reply.get("result", {}), reply)
            await self.wait_for(lambda: self.me_calls() >= 5)
            labels_while_unchanged = transport.labels()
            self.fake.set_account(balance=7)
            await self.wait_for(lambda: transport.labels()[-1:] == ["ada@example.com · 7 credits" + self.on])
            await asyncio.sleep(BEAT * 4)
            return before_chat, labels_while_unchanged, transport.labels()

        (before_chat, unchanged, labels), after_stop = self.run_agent(script)
        self.assertEqual(before_chat, 0, "no chat open yet: nothing is asked")
        self.assertEqual(unchanged, [label], "the same label is not sent again on every beat")
        self.assertEqual(labels, [label, "ada@example.com · 7 credits" + self.on], "a changed label is sent once")
        self.assertEqual(after_stop, 0, "the heartbeat ends with the process")

    def test_session_start_reports_solidcraft_version_and_os(self):
        async def script(transport):
            await transport.request(1, "initialize", INITIALIZE)
            reply = await transport.request(2, "session/new", {"cwd": "/tmp", "mcpServers": []})
            self.assertIn("sessionId", reply.get("result", {}), reply)
            await self.wait_for(lambda: len(self.fake.calls_to("/v1/me/app-installations/report")) > 0)
            return self.fake.calls_to("/v1/me/app-installations/report")[-1].json

        body, _ = self.run_agent(script)
        self.assertEqual(body, {
            "installed_version": "0.26.0",
            "os_name": platform.system()[:80],
            "os_version": platform.release()[:120],
        })

    def test_a_sign_in_revoked_on_the_website_shows_signed_out_and_the_heartbeat_asks_nothing_more(self):
        async def script(transport):
            await transport.request(1, "initialize", INITIALIZE)
            await transport.request(2, "session/new", {"cwd": "/tmp", "mcpServers": []})
            await self.wait_for(lambda: len(transport.labels()) == 1)
            with self.fake.lock:   # Settings → Devices → Revoke
                for grant in self.fake.grants.values():
                    grant.revoked = True
            await self.wait_for(lambda: transport.labels()[-1:] == [status.signed_out_label(self.fake.url)])
            await asyncio.sleep(BEAT * 2)
            calls, labels = self.me_calls(), len(transport.labels())
            await asyncio.sleep(BEAT * 10)
            return self.me_calls() - calls, len(transport.labels()) - labels

        (calls, labels), _ = self.run_agent(script)
        self.assertFalse(os.path.exists(os.path.join(os.environ["ORIGINSHAPE_HOME"], "oscar-solidcraft",
                                                     "signed-in.json")))
        self.assertEqual(calls, 0, "signed out: the heartbeat asks the server nothing")
        self.assertEqual(labels, 0, "and sends the signed-out label only once")

    def test_failed_calls_keep_the_label_and_the_heartbeat(self):
        label = "ada@example.com · 42.5 credits" + self.on
        real_label = status.label
        broken = {"left": 1}

        def label_once_broken(*args, **kwargs):
            if broken["left"]:
                broken["left"] -= 1
                raise RuntimeError("an answer nobody expected")
            return real_label(*args, **kwargs)

        async def script(transport):
            await transport.request(1, "initialize", INITIALIZE)
            await transport.request(2, "session/new", {"cwd": "/tmp", "mcpServers": []})
            await self.wait_for(lambda: transport.labels() == [label])
            self.fake.fail("/v1/me", 503, times=2)
            self.fake.fail("/v1/me", 0)
            with mock.patch.object(acp.status, "label", side_effect=label_once_broken):
                failing = self.me_calls()
                await self.wait_for(lambda: self.me_calls() >= failing + 6)
            return transport.labels()

        labels, _ = self.run_agent(script)
        self.assertEqual(broken["left"], 0, "the unexpected error was raised")
        self.assertEqual(labels, [label], "offline or confused: the label stays as it was")


class HeartbeatSchedulingTest(unittest.TestCase):
    def test_heartbeat_reuses_an_in_progress_initial_refresh_then_refreshes_normally(self):
        async def scenario():
            agent = Agent(QueueTransport())
            entered = asyncio.Event()
            release = asyncio.Event()
            calls = []

            async def refresh(force, only_changes=False):
                calls.append((force, only_changes))
                if len(calls) == 1:
                    entered.set()
                    await release.wait()

            agent._refresh_status = refresh
            agent.status_soon()
            initial = agent._status_task
            await entered.wait()

            await agent._heartbeat_refresh()
            self.assertEqual(calls, [(False, False)], "heartbeat must not overlap the initial refresh")

            release.set()
            await initial
            await agent._heartbeat_refresh()
            self.assertEqual(calls, [(False, False), (True, True)])

        asyncio.run(scenario())

    def test_heartbeat_cycles_run_serially_and_stop_on_cancellation(self):
        async def scenario():
            agent = Agent(QueueTransport())
            agent.sessions["one"] = Session(id="one", cwd="", model="", models=[])
            first_started, second_started = asyncio.Event(), asyncio.Event()
            release_first = asyncio.Event()
            active = maximum_active = calls = 0

            async def refresh(force, only_changes=False):
                nonlocal active, maximum_active, calls
                calls += 1
                active += 1
                maximum_active = max(maximum_active, active)
                try:
                    if calls == 1:
                        first_started.set()
                        await release_first.wait()
                    else:
                        second_started.set()
                        await asyncio.Event().wait()
                finally:
                    active -= 1

            agent._refresh_status = refresh
            with mock.patch.object(acp, "HEARTBEAT_S", 0):
                heartbeat = asyncio.create_task(agent._heartbeat())
                await first_started.wait()
                release_first.set()
                await second_started.wait()
                self.assertEqual(maximum_active, 1)
                heartbeat.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await heartbeat

            self.assertEqual(calls, 2)
            self.assertEqual(active, 0, "cancellation releases the current refresh")

        asyncio.run(scenario())

    def test_one_agents_initial_refresh_does_not_block_another_agents_heartbeat(self):
        async def scenario():
            first, second = Agent(QueueTransport()), Agent(QueueTransport())
            first_started, second_started = asyncio.Event(), asyncio.Event()
            release_first, release_second = asyncio.Event(), asyncio.Event()

            async def first_refresh(force, only_changes=False):
                first_started.set()
                await release_first.wait()

            async def second_refresh(force, only_changes=False):
                second_started.set()
                await release_second.wait()

            first._refresh_status = first_refresh
            second._refresh_status = second_refresh
            first.status_soon()
            initial = first._status_task
            await first_started.wait()

            waiting = asyncio.create_task(second._heartbeat_refresh())
            await second_started.wait()
            await first._heartbeat_refresh()
            self.assertFalse(waiting.done(), "the second agent is making its own refresh")

            release_first.set()
            release_second.set()
            await initial
            await waiting

        asyncio.run(scenario())


if __name__ == "__main__":
    unittest.main()
