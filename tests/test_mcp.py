"""mcp: the client against a real stdio child (support/fake_mcp.py): handshake, paged tool list, instructions, calls,
cancellation with notifications/cancelled, a server that fails to start, and clean shutdown."""

import asyncio
import json
import os
import sys
import time
import unittest

from unittest import mock

from oscar_solidcraft import identity, mcp
from oscar_solidcraft.jsonrpc import ConnectionClosed, RemoteError
from oscar_solidcraft.mcp import McpServer, McpServerSpec, McpStartError
from support import isolation

FAKE_MCP = os.path.join(os.path.dirname(__file__), "support", "fake_mcp.py")


def spec(*extra: str, name: str = "solidcraft-app", log: str = "") -> McpServerSpec:
    args = [FAKE_MCP, *extra] + (["--log", log] if log else [])
    return McpServerSpec(name=name, command=sys.executable, args=args)


def received(log: str) -> list[dict]:
    with open(log, encoding="utf-8") as f:
        return [json.loads(line) for line in f]


def run(coroutine, timeout: float = 30):
    return asyncio.run(asyncio.wait_for(coroutine, timeout))


class SpecTest(unittest.TestCase):
    def test_acp_entries(self):
        parsed = McpServerSpec.from_acp({"name": "solidcraft-app", "command": "/x/solidcraft-cli",
                                         "args": ["mcp", "--connect", "127.0.0.1:5"],
                                         "env": [{"name": "A", "value": "1"}, {"name": "", "value": "x"}, "junk"]})
        self.assertEqual((parsed.name, parsed.command, parsed.args, parsed.env),
                         ("solidcraft-app", "/x/solidcraft-cli", ["mcp", "--connect", "127.0.0.1:5"], {"A": "1"}))
        for bad in ({"name": "web", "type": "http", "url": "https://x"}, {"name": "n"}, "junk",
                    {"name": "n", "command": "  "}, {"name": "n", "command": "x", "args": ["a\0b"]},
                    {"name": "n", "command": "x", "args": ["a"] * (mcp.MAX_ARGS + 1)},
                    {"name": "n", "command": "x", "env": [{"name": f"V{i}", "value": "1"}
                                                         for i in range(mcp.MAX_ENV + 1)]}):
            with self.assertRaises(ValueError):
                McpServerSpec.from_acp(bad)

    def test_names_and_environment_are_cleaned(self):
        parsed = McpServerSpec.from_acp({"name": "evil\nname\x1b[31m" + "x" * 200, "command": "/bin/x",
                                         "env": [{"name": "A=B", "value": "1"}, {"name": "C", "value": "nul\0"},
                                                 {"name": "D", "value": "ok"}]})
        self.assertTrue(parsed.name.isprintable())
        self.assertLessEqual(len(parsed.name), mcp.MAX_NAME_CHARS)
        self.assertEqual(parsed.env, {"D": "ok"})

    def test_the_child_environment_turns_solidcrafts_all_tools_on(self):
        """The live Assistant panel's server lists eight tools unless the switch is set, so Oscar sets it — unless
        the app, the operator or this program's caller already decided it."""
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop(mcp.ALL_TOOLS_ENV, None)
            os.environ.pop("OSCAR_MCP_ALL_TOOLS", None)
            env = mcp._child_env(spec())
            self.assertEqual(env[mcp.ALL_TOOLS_ENV], "1")
        with mock.patch.dict(os.environ, {mcp.ALL_TOOLS_ENV: "0"}):
            self.assertEqual(mcp._child_env(spec())[mcp.ALL_TOOLS_ENV], "0",
                             "an operator's choice is never overridden")
        entry = McpServerSpec(name="solidcraft-app", command="/x/solidcraft-cli", args=["mcp"],
                              env={mcp.ALL_TOOLS_ENV: "0"})
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop(mcp.ALL_TOOLS_ENV, None)
            self.assertEqual(mcp._child_env(entry)[mcp.ALL_TOOLS_ENV], "0",
                             "the app's own entry wins")
        for off in ("off", "0", "no"):
            with mock.patch.dict(os.environ, {"OSCAR_MCP_ALL_TOOLS": off}, clear=False):
                os.environ.pop(mcp.ALL_TOOLS_ENV, None)
                self.assertNotIn(mcp.ALL_TOOLS_ENV, mcp._child_env(spec()),
                                 f"OSCAR_MCP_ALL_TOOLS={off} leaves the choice to the environment")


class ServerTest(unittest.TestCase):
    def setUp(self):
        self.log = os.path.join(isolation.fresh_dir("mcp_"), "received.jsonl")

    def test_handshake_tools_and_calls(self):
        async def scenario():
            server = McpServer(spec(log=self.log), cwd="/nonexistent/folder")
            try:
                await server.start()
                self.assertTrue(server.alive)
                self.assertIn("Fake SolidCraft", server.instructions)
                names = [t["name"] for t in server.tools]
                self.assertIn("batch", names)
                self.assertIn("crash_reports", names, "the client lists everything; the catalog filters")
                batch = await server.call_tool("batch", {"commands": [{"command": "solid.box"}]})
                measure = await server.call_tool("measure", {})
                shot = await server.call_tool("screenshot", {})
                with self.assertRaises(RemoteError):
                    await server.call_tool("no_such_tool", {})
            finally:
                await server.close()
            self.assertFalse(server.alive)
            return batch, measure, shot

        batch, measure, shot = run(scenario())
        self.assertEqual(json.loads(batch["content"][0]["text"])["applied"], 1)
        self.assertEqual(json.loads(measure["content"][0]["text"])["total_volume"], 24000.0)
        self.assertEqual(shot["content"][0]["mimeType"], "image/png")
        methods = [m.get("method") for m in received(self.log)]
        self.assertEqual(methods[:4], ["initialize", "notifications/initialized", "tools/list", "tools/list"])
        hello = received(self.log)[0]["params"]
        self.assertEqual(hello["protocolVersion"], "2025-06-18")
        self.assertEqual(hello["clientInfo"]["name"], "oscar-solidcraft")
        self.assertEqual(received(self.log)[3]["params"], {"cursor": "page2"})

    def test_cancel_sends_notifications_cancelled(self):
        async def scenario():
            server = McpServer(spec(log=self.log))
            await server.start()
            try:
                task = asyncio.create_task(server.call_tool("slow", {}))
                await asyncio.sleep(0.3)
                start = time.monotonic()
                task.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await task
                took = time.monotonic() - start
                with self.assertRaises(asyncio.TimeoutError):
                    await server.call_tool("slow", {}, timeout=0.2)
                return took
            finally:
                await server.close()

        took = run(scenario())
        self.assertLess(took, 1.0)
        messages = received(self.log)
        calls = [m["id"] for m in messages if m.get("method") == "tools/call"]
        cancels = [m["params"] for m in messages if m.get("method") == "notifications/cancelled"]
        self.assertEqual([c["requestId"] for c in cancels], calls)
        self.assertEqual(cancels[0]["reason"], "The user stopped the message.")

    def test_servers_that_cannot_start(self):
        async def scenario():
            for server in (McpServer(spec("--die-on-start")),
                           McpServer(McpServerSpec("ghost", "/no/such/solidcraft-cli", ["mcp"])),
                           McpServer(McpServerSpec("silent", sys.executable, ["-c", "import time; time.sleep(30)"]))):
                with self.assertRaises(McpStartError) as caught:
                    await server.start(timeout=1.0)
                self.assertTrue(str(caught.exception).startswith(server.name))
                self.assertFalse(server.alive)
                with self.assertRaises(ConnectionClosed):
                    await server.call_tool("batch", {})

        run(scenario())

    def test_a_chatty_server_never_blocks_and_its_stderr_log_is_capped(self):
        chatter = 3 * 1024 * 1024   # far more than a pipe holds
        stderr_log = os.path.join(identity.logs_dir(), "mcp-chatty.log")

        async def scenario():
            server = McpServer(spec("--chatty", str(chatter), name="chatty"))
            try:
                with mock.patch.object(mcp, "STDERR_CAP_BYTES", 64 * 1024):
                    await server.start(timeout=20)
                    return await server.call_tool("measure", {})
            finally:
                await server.close()

        result = run(scenario())
        self.assertIn("total_volume", result["content"][0]["text"])
        self.assertLessEqual(os.path.getsize(stderr_log), 64 * 1024)
        if os.name != "nt":
            self.assertEqual(os.stat(stderr_log).st_mode & 0o777, 0o600)

    def test_long_instructions_and_endless_tool_pages_are_bounded(self):
        async def scenario():
            server = McpServer(spec("--long-instructions", "100000", "--endless-pages"))
            try:
                await server.start()
                return server.instructions, server.tools
            finally:
                await server.close()

        instructions, listed = run(scenario())
        self.assertEqual(len(instructions), mcp.MAX_INSTRUCTIONS_CHARS)
        self.assertEqual(len(listed), mcp.MAX_TOOL_PAGES, "one tool per page, and no more pages than the limit")

    def test_a_server_that_dies_mid_call(self):
        async def scenario():
            server = McpServer(spec())
            await server.start()
            task = asyncio.create_task(server.call_tool("slow", {}))
            await asyncio.sleep(0.2)
            server._process.kill()
            with self.assertRaises(ConnectionClosed):
                await task
            await server.close()

        run(scenario())


if __name__ == "__main__":
    unittest.main()
