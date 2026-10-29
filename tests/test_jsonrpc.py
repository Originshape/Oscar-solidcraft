"""jsonrpc: newline-delimited JSON-RPC 2.0 framing, concurrency and errors, over an in-memory transport and over the
real stdio transport."""

import asyncio
import io
import json
import os
import subprocess
import sys
import textwrap
import unittest

from oscar_solidcraft import jsonrpc
from oscar_solidcraft.errors import AgentError
from oscar_solidcraft.jsonrpc import Connection, ConnectionClosed, RemoteError, StdioTransport


class MemoryTransport:
    """Lines in (``feed``), lines out (``sent``)."""

    def __init__(self):
        self.incoming: asyncio.Queue = asyncio.Queue()
        self.sent: list[dict] = []
        self.raw: list[bytes] = []

    def feed(self, value) -> None:
        self.incoming.put_nowait(value if isinstance(value, (bytes, type(None))) else
                                 (json.dumps(value) + "\n").encode())

    async def read_line(self):
        return await self.incoming.get()

    async def write_line(self, data: bytes) -> None:
        self.raw.append(data)
        self.sent.append(json.loads(data))

    async def close(self) -> None:
        pass


def run(coroutine):
    return asyncio.run(asyncio.wait_for(coroutine, 10))


class ConnectionTest(unittest.TestCase):
    def test_requests_run_concurrently_and_are_answered_by_id(self):
        async def scenario():
            transport = MemoryTransport()
            release = asyncio.Event()

            async def on_request(method, params):
                if method == "slow":
                    await release.wait()
                    return {"slow": True}
                if method == "fast":
                    release.set()
                    return {"fast": params["n"]}
                raise AgentError(-32601, f"Method not found: {method}")

            conn = Connection(transport, name="t", on_request=on_request)
            serving = asyncio.create_task(conn.serve())
            transport.feed({"jsonrpc": "2.0", "id": 1, "method": "slow"})
            transport.feed({"jsonrpc": "2.0", "id": "two", "method": "fast", "params": {"n": 2}})
            transport.feed({"jsonrpc": "2.0", "id": 3, "method": "nope"})
            while len(transport.sent) < 3:
                await asyncio.sleep(0.01)
            transport.feed(None)
            await serving
            return transport

        transport = run(scenario())
        by_id = {m["id"]: m for m in transport.sent}
        self.assertEqual(by_id["two"]["result"], {"fast": 2})
        self.assertEqual(by_id[1]["result"], {"slow": True})
        self.assertEqual(by_id[3]["error"], {"code": -32601, "message": "Method not found: nope"})
        self.assertEqual([m["id"] for m in transport.sent][-1], 1, "the slow one answered last")
        for data in transport.raw:   # one JSON object per line, no embedded newline
            self.assertTrue(data.endswith(b"\n"))
            self.assertEqual(data.count(b"\n"), 1)

    def test_a_handler_crash_is_answered_without_a_traceback(self):
        async def scenario():
            transport = MemoryTransport()

            async def on_request(method, params):
                raise KeyError("authorization secret-ish detail")

            conn = Connection(transport, name="t", on_request=on_request)
            serving = asyncio.create_task(conn.serve())
            transport.feed({"jsonrpc": "2.0", "id": 9, "method": "x"})
            while not transport.sent:
                await asyncio.sleep(0.01)
            transport.feed(None)
            await serving
            return transport.sent[0]

        reply = run(scenario())
        self.assertEqual(reply["error"]["code"], -32603)
        self.assertNotIn("auth", reply["error"]["message"].lower())
        self.assertNotIn("secret", reply["error"]["message"])

    def test_garbage_lines_are_ignored_and_notifications_get_no_answer(self):
        async def scenario():
            transport = MemoryTransport()
            seen = []

            async def on_notification(method, params):
                seen.append((method, params))

            conn = Connection(transport, name="t", on_notification=on_notification)
            serving = asyncio.create_task(conn.serve())
            for junk in (b"not json\n", b"[1,2]\n", b"\n", b'{"jsonrpc":"2.0","id":77,"result":{}}\n'):
                transport.feed(junk)
            transport.feed({"jsonrpc": "2.0", "method": "session/cancel", "params": {"sessionId": "s"}})
            await asyncio.sleep(0.05)
            transport.feed(None)
            await serving
            return transport.sent, seen

        sent, seen = run(scenario())
        self.assertEqual(sent, [])
        self.assertEqual(seen, [("session/cancel", {"sessionId": "s"})])

    def test_hostile_nesting_and_ids_never_stop_the_connection(self):
        async def scenario():
            transport = MemoryTransport()
            handled = []

            async def on_request(method, params):
                handled.append(method)
                return {"ok": True}

            conn = Connection(transport, name="t", on_request=on_request)
            serving = asyncio.create_task(conn.serve())
            waiting = asyncio.create_task(conn.request("ask"))
            deep = '{"a":' * (jsonrpc.MAX_DEPTH + 5) + "1" + "}" * (jsonrpc.MAX_DEPTH + 5)
            very_deep = "[" * 100_000 + "]" * 100_000   # json.loads itself gives up (RecursionError)
            transport.feed(f'{{"jsonrpc":"2.0","id":5,"method":"x","params":{deep}}}\n'.encode())
            transport.feed(f'{{"jsonrpc":"2.0","id":6,"method":"x","params":{very_deep}}}\n'.encode())
            transport.feed(b'{"jsonrpc":"2.0","id":[1],"method":"x"}\n')     # an id that is not a string or number
            transport.feed(b'{"jsonrpc":"2.0","id":{"a":1},"result":{}}\n')  # a reply with an unhashable id
            while not transport.sent:
                await asyncio.sleep(0.01)
            transport.feed(f'{{"jsonrpc":"2.0","id":{transport.sent[0]["id"]},"result":{deep}}}\n'.encode())
            with self.assertRaises(RemoteError) as caught:
                await waiting   # the deep answer fails the call it answers instead of being read
            self.assertEqual(caught.exception.code, jsonrpc.INVALID_REQUEST)
            transport.feed({"jsonrpc": "2.0", "id": 9, "method": "fine"})   # and the connection still works
            while not any(m.get("id") == 9 for m in transport.sent):
                await asyncio.sleep(0.01)
            transport.feed(None)
            await serving
            return transport.sent, handled

        sent, handled = run(scenario())
        self.assertEqual(handled, ["fine"], "nothing too deep or oddly addressed reached a handler")
        errors = {m.get("id"): m["error"]["code"] for m in sent if "error" in m}
        self.assertEqual(errors, {5: jsonrpc.INVALID_REQUEST, None: jsonrpc.INVALID_REQUEST})
        self.assertEqual(next(m for m in sent if m.get("id") == 9)["result"], {"ok": True})

    def test_outgoing_requests_resolve_fail_and_close(self):
        async def scenario():
            transport = MemoryTransport()
            conn = Connection(transport, name="peer")
            serving = asyncio.create_task(conn.serve())
            ids = []
            first = asyncio.create_task(conn.request("a", {"x": 1}, on_sent=ids.append))
            second = asyncio.create_task(conn.request("b"))
            third = asyncio.create_task(conn.request("c"))
            while len(transport.sent) < 3:
                await asyncio.sleep(0.01)
            transport.feed({"jsonrpc": "2.0", "id": transport.sent[1]["id"],
                            "error": {"code": -32602, "message": "bad"}})
            transport.feed({"jsonrpc": "2.0", "id": transport.sent[0]["id"], "result": {"ok": 1}})
            self.assertEqual(await first, {"ok": 1})
            with self.assertRaises(RemoteError) as caught:
                await second
            self.assertEqual((caught.exception.code, caught.exception.message), (-32602, "bad"))
            transport.feed(None)   # EOF: what is still waiting fails
            with self.assertRaises(ConnectionClosed):
                await third
            await serving
            with self.assertRaises(ConnectionClosed):
                await conn.request("late")
            self.assertEqual(ids, [transport.sent[0]["id"]])
            self.assertEqual(transport.sent[1], {"jsonrpc": "2.0", "id": transport.sent[1]["id"], "method": "b"})

        run(scenario())

    def test_a_request_can_time_out(self):
        async def scenario():
            transport = MemoryTransport()
            conn = Connection(transport, name="peer")
            serving = asyncio.create_task(conn.serve())
            with self.assertRaises(asyncio.TimeoutError):
                await conn.request("never", timeout=0.05)
            transport.feed(None)
            await serving

        run(scenario())


class StdioTransportTest(unittest.TestCase):
    def test_lines_in_and_out_through_real_pipes(self):
        read_fd, write_fd = os.pipe()
        out = io.BytesIO()

        async def scenario():
            transport = StdioTransport(stdin=os.fdopen(read_fd, "rb"), stdout=out)
            with os.fdopen(write_fd, "wb") as writer:
                writer.write(b'{"a":1}\n{"b":"\xc3\xa9"}\n')
            self.assertEqual(await transport.read_line(), b'{"a":1}\n')
            self.assertEqual(await transport.read_line(), '{"b":"é"}\n'.encode())
            self.assertIsNone(await transport.read_line())
            await transport.write_line(b'{"c":3}\n')
            transport.flush(2.0)
            await transport.close()

        run(scenario())
        self.assertEqual(out.getvalue(), b'{"c":3}\n')

    def test_only_the_protocol_writer_reaches_stdout_and_children_cannot_read_stdin(self):
        """``stdio_transport()`` in a real process: a stray print, a child that inherits fd 1 and a child that reads
        fd 0 all miss the protocol stream; the client's lines still arrive and the replies go out."""
        script = textwrap.dedent("""
            import asyncio, subprocess, sys
            from oscar_solidcraft import jsonrpc

            async def main():
                transport = jsonrpc.stdio_transport()
                print("stray print")
                subprocess.run([sys.executable, "-c", "print('child on fd 1')"])
                child = subprocess.run([sys.executable, "-c", "import sys; print(len(sys.stdin.buffer.read()))"],
                                       stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
                line = await transport.read_line()
                reply = b'{"child_read":' + child.stdout.strip() + b',"got":' + line.strip() + b'}\\n'
                await transport.write_line(reply)
                transport.flush(2.0)

            asyncio.run(main())
        """)
        proc = subprocess.run([sys.executable, "-c", script], input=b'{"hello":1}\n', capture_output=True,
                              timeout=30, env={**os.environ, "PYTHONPATH": os.pathsep.join(sys.path)})
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(proc.stdout, b'{"child_read":0,"got":{"hello":1}}\n')

    def test_tracebacks_and_warnings_never_reach_stderr(self):
        """SolidCraft shows the agent's last stderr lines to the user; a traceback there would show file paths."""
        script = textwrap.dedent("""
            import asyncio, gc, threading, warnings
            from oscar_solidcraft import acp, logs

            acp.quiet_stderr()

            def boom():
                raise RuntimeError("https://app.example/callback?code=SECRET-CODE")

            thread = threading.Thread(target=boom, name="probe")
            thread.start()
            thread.join()
            warnings.warn("a warning that names a file: bracket.step")

            async def main():
                asyncio.get_running_loop().set_exception_handler(acp._task_failed)
                asyncio.get_running_loop().create_task(asyncio.sleep(0, result=None)).add_done_callback(
                    lambda t: (_ for _ in ()).throw(ValueError("in a callback")))
                async def fail():
                    raise KeyError("x")
                task = asyncio.ensure_future(fail())
                await asyncio.sleep(0.05)
                del task
                gc.collect()
                await asyncio.sleep(0.05)

            asyncio.run(main())
            print(sorted({e.get("event") for e in logs.tail(20) if e.get("kind") == "python"}))
        """)
        proc = subprocess.run([sys.executable, "-c", script], capture_output=True, timeout=30,
                              env={**os.environ, "PYTHONPATH": os.pathsep.join(sys.path)})
        self.assertEqual(proc.stderr, b"")
        self.assertEqual(proc.stdout.strip(), b"['task_failed', 'thread_failed', 'warning']")


if __name__ == "__main__":
    unittest.main()
