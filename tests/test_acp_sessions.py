"""acp: many sessions in one process (SolidCraft's "New chat" reuses the agent), set_model / config options, and
cancel routing, without a subprocess. Also the bounds on what a client sends: its name and version, the number of
tool servers and the size of its note for agents."""

import asyncio
import os
import unittest
from unittest import mock

from oscar_solidcraft import acp, gateway, turn
from oscar_solidcraft.acp import MAX_SESSIONS, Agent, Session, _config_options
from oscar_solidcraft.auth import account, discovery, keystore, session as auth_session
from oscar_solidcraft.auth.account import ModelInfo
from oscar_solidcraft.auth.transport import TokenSet
from oscar_solidcraft.errors import InvalidParams
from support.fake_originshape import FakeOriginShape

MODELS = [ModelInfo("origin1", "Origin1"), ModelInfo("origin1-super", "Origin1 Super")]


class NullTransport:
    async def read_line(self):
        return None

    async def write_line(self, data: bytes) -> None:
        pass

    async def close(self) -> None:
        pass


class FakeServer:
    def __init__(self):
        self.closed = False
        self.name = "solidcraft-app"

    async def close(self):
        self.closed = True


def session(n: int) -> Session:
    return Session(id=f"s{n}", cwd="/tmp", model="origin1", models=list(MODELS), servers=[FakeServer()])


class SessionsTest(unittest.TestCase):
    def test_the_oldest_idle_sessions_are_closed_beyond_the_limit(self):
        async def scenario():
            agent = Agent(NullTransport())
            busy = session(0)
            busy.turn_task = asyncio.get_running_loop().create_future()   # a turn still running
            created = [busy] + [session(n) for n in range(1, MAX_SESSIONS + 3)]
            for item in created:
                agent.sessions[item.id] = item
                await agent._evict()
            busy.turn_task.cancel()
            return agent, created

        agent, created = asyncio.run(scenario())
        self.assertEqual(len(agent.sessions), MAX_SESSIONS)
        self.assertIn("s0", agent.sessions, "a session with a running turn is never closed")
        self.assertEqual([s.id for s in created if s.servers[0].closed], ["s1", "s2", "s3"])
        self.assertIn(f"s{MAX_SESSIONS + 2}", agent.sessions)

    def test_models_and_options(self):
        async def scenario():
            agent = Agent(NullTransport())
            agent.sessions["a"] = session(1)
            agent.sessions["a"].id = "a"
            self.assertEqual(await agent.set_model({"sessionId": "a", "modelId": "origin1-super"}), {})
            self.assertEqual(agent.sessions["a"].model, "origin1-super")
            with self.assertRaises(InvalidParams):
                await agent.set_model({"sessionId": "a", "modelId": "claude-whatever"})
            with self.assertRaises(InvalidParams):
                await agent.set_model({"sessionId": "gone", "modelId": "origin1"})
            reply = await agent.set_config_option({"sessionId": "a", "configId": "model", "value": "origin1"})
            self.assertEqual(reply["configOptions"][0]["currentValue"], "origin1")
            with self.assertRaises(InvalidParams):
                await agent.set_config_option({"sessionId": "a", "configId": "mode", "value": "x"})
            agent.cancel("nobody")   # cancelling an unknown or idle session is harmless
            agent.cancel("a")

        asyncio.run(scenario())

    def test_config_options_shape(self):
        options = _config_options(session(1))
        self.assertEqual(options, [{"id": "model", "name": "Model", "category": "model", "type": "select",
                                    "currentValue": "origin1",
                                    "options": [{"value": "origin1", "name": "Origin1", "description": ""},
                                                {"value": "origin1-super", "name": "Origin1 Super",
                                                 "description": ""}]}])


class ClientInputTest(unittest.TestCase):
    def test_what_the_client_says_about_itself_is_short_printable_text(self):
        async def scenario():
            agent = Agent(NullTransport())
            await agent.initialize({"protocolVersion": 1, "clientInfo": {
                "name": "solid\ncraft" + "n" * 500, "title": ["not", "text"],
                "version": "0.26.0\r\nX-Injected: 1", "extra": "x" * 10_000}})
            return agent

        agent = asyncio.run(scenario())
        self.assertEqual(set(agent.client_info), {"name", "version"})
        self.assertLessEqual(len(agent.client_info["name"]), acp.MAX_CLIENT_FIELD)
        self.assertTrue(all(v.isprintable() for v in agent.client_info.values()))
        header = gateway.request_headers("s", agent.client_version)["x-oscar-client"]
        self.assertRegex(header, r"^oscar-solidcraft/[0-9.]+\+solidcraft-[A-Za-z0-9._-]{1,40}$")
        self.assertNotIn("\n", turn.context_line(agent.client_info))

    def test_session_new_bounds_tool_servers_and_the_note_for_agents(self):
        fake = FakeOriginShape()
        self.addCleanup(fake.close)
        for reset in (discovery.clear_cache, auth_session.reset_sessions, keystore.reset_memory,
                      account.clear_model_cache):
            reset()
            self.addCleanup(reset)
        patcher = mock.patch.dict(os.environ, {"OSCAR_API_URL": fake.url})
        patcher.start()
        self.addCleanup(patcher.stop)
        data = fake.issue_tokens()
        auth_session.get_session(fake.url).complete_sign_in(TokenSet(data["access_token"], data["refresh_token"]))
        servers = [{"name": f"s{n}", "command": "/no/such/tool-server"} for n in range(acp.MAX_MCP_SERVERS + 4)]

        async def scenario():
            agent = Agent(NullTransport())
            with mock.patch.object(acp, "McpServer") as started:
                started.return_value.start = mock.AsyncMock(side_effect=OSError)
                started.return_value.close = mock.AsyncMock()
                started.return_value.name = "x"
                reply = await agent.new_session({"cwd": "/tmp", "mcpServers": servers, "_meta": {
                    "systemPrompt": {"append": "a" * (acp.MAX_SYSTEM_APPEND * 3)}}})
                count = started.call_count
            created = agent.sessions[reply["sessionId"]]
            await agent.shutdown()
            return created, count

        created, count = asyncio.run(scenario())
        self.assertEqual(count, acp.MAX_MCP_SERVERS, "no more tool servers are started than the limit")
        self.assertIn(f"only the first {acp.MAX_MCP_SERVERS}", created.startup_problems[0])
        self.assertEqual(len(created.system_append), acp.MAX_SYSTEM_APPEND)

    def test_session_schedules_initial_status_before_eviction_can_yield(self):
        fake = FakeOriginShape()
        self.addCleanup(fake.close)
        for reset in (discovery.clear_cache, auth_session.reset_sessions, keystore.reset_memory,
                      account.clear_model_cache):
            reset()
            self.addCleanup(reset)
        patcher = mock.patch.dict(os.environ, {"OSCAR_API_URL": fake.url})
        patcher.start()
        self.addCleanup(patcher.stop)
        data = fake.issue_tokens()
        auth_session.get_session(fake.url).complete_sign_in(TokenSet(data["access_token"], data["refresh_token"]))

        async def scenario():
            agent = Agent(NullTransport())
            eviction_started, release_eviction = asyncio.Event(), asyncio.Event()

            async def wait_for_eviction():
                eviction_started.set()
                await release_eviction.wait()

            agent._evict = wait_for_eviction
            creating = asyncio.create_task(agent.new_session({"cwd": "/tmp", "mcpServers": []}))
            await eviction_started.wait()
            initial_status = agent._status_task
            self.assertIsNotNone(initial_status, "the initial status refresh must be owned before eviction yields")
            release_eviction.set()
            reply = await creating
            if initial_status is not None:
                await initial_status
            await agent.shutdown()
            return reply

        reply = asyncio.run(scenario())
        self.assertIn("sessionId", reply)


if __name__ == "__main__":
    unittest.main()
