"""records: what leaves the computer when a chat is shared (cleaned, cut to the server's limits, only files SolidCraft
wrote in the turn), and the recorder: it asks again before every request, retries what is worth it, sends each file
once, stays within its queue and gives what is left one try when the program ends."""

import json
import os
import threading
import time
import unittest
from unittest import mock

from oscar_solidcraft import records
from oscar_solidcraft.auth.transport import AuthError, AuthUnavailable, Reply, SignedOut
from oscar_solidcraft.records import Recorder, TurnRecord, clean, read_made, turn_body, upload_name
from oscar_solidcraft.transcript import File, Step, Transcript
from support import isolation

URL, ADA = "https://app.example.com", "ada@example.com"


def record(turn: int = 0, *, files=(), prompt: str = "make a box", **extra) -> TurnRecord:
    return TurnRecord("chat-1", turn, Transcript(prompt), files=list(files), **extra)


class FakeSession:
    """An ``AuthSession`` that answers from a list (then 200), and keeps what was sent."""

    def __init__(self, *answers):
        self.answers = list(answers)
        self.sent: list[tuple[str, object]] = []
        self.email = ADA
        self.signed_in = self.fresh = True
        self.refreshed = 0
        self.hold: threading.Event | None = None

    def has_session(self):
        return self.signed_in

    def ready(self):
        return self.fresh

    def account(self, force=False):
        self.refreshed += 1

    def authorized_request(self, method, path, *, timeout, json_body=None, content=None):
        self.sent.append((path, json_body if content is None else content))
        if self.hold is not None:
            self.hold.wait(10)
        answer = self.answers.pop(0) if self.answers else 200
        if isinstance(answer, Exception):
            raise answer
        status, headers, body = answer if isinstance(answer, tuple) else (answer, {}, b"{}")
        return Reply(status, headers, body)

    def paths(self):
        return [path for path, _ in self.sent]


class BodyTest(unittest.TestCase):
    def test_the_body(self):
        transcript = Transcript("make a box", started_at=1_790_000_000)
        transcript.steps = [Step("batch", "Run solid.box", "solid.box {}", "ok", True), Step("save", "Save the design")]
        transcript.design = "Bracket"
        transcript.said([{"type": "text", "text": "Done."}])
        body = turn_body(TurnRecord("c", 2, transcript, title="make a box", model="origin1",
                                    client="oscar-solidcraft/1", ok=True, finished_at=1_790_000_060))
        self.assertEqual(body, {
            "project": "Bracket", "title": "make a box", "model": "origin1", "prompt": "make a box", "reply": "Done.",
            "ok": True, "stopped": False, "client": "oscar-solidcraft/1", "started_at": "2026-09-21T14:13:20Z",
            "finished_at": "2026-09-21T14:14:20Z", "steps": [
                {"tool": "batch", "title": "Run solid.box", "ok": True, "script": "solid.box {}", "detail": "ok"},
                {"tool": "save", "title": "Save the design", "ok": False, "script": None,
                 "detail": "Stopped before it finished."}]})

    def test_texts_are_cleaned_before_they_are_cut(self):
        home = os.path.expanduser("~")
        key = "sk-ant-api03-" + "Z" * 40
        self.assertEqual(clean(f"{home}/parts/a.step and {home}", 100), "~/parts/a.step and ~")
        self.assertEqual(clean(json.dumps(home + "\\x"), 100), '"~\\\\x"')
        self.assertEqual(clean(home + "house/a", 500), home + "house/a", "another folder that starts the same")
        cut = clean("x" * 20 + key, 30)
        self.assertNotIn("sk-ant", cut)
        self.assertEqual(clean("a\x00b", 10), "ab")
        self.assertEqual(clean(None, 10), "")

    def test_a_windows_home_inside_json(self):
        with mock.patch.object(records.os.path, "expanduser", return_value="C:\\Users\\ada"):
            self.assertEqual(clean(json.dumps({"path": "C:\\Users\\ada\\a.sc"}), 100), '{"path": "~\\\\a.sc"}')

    def test_every_step_is_kept_within_the_size(self):
        steps = [Step("batch", f"step {n}", "s" * 90_000, "d" * 3_000, True) for n in range(60)]
        transcript = Transcript("p", steps=steps)
        body = turn_body(TurnRecord("c", 0, transcript))
        self.assertEqual(len(body["steps"]), 60)
        self.assertLessEqual(len(json.dumps(body["steps"])), records.STEPS_BYTES)
        self.assertTrue(body["steps"][0]["script"])
        self.assertIsNone(body["steps"][-1]["script"])
        many = Transcript("p", steps=[Step("t", "t")] * 900)
        self.assertEqual(len(turn_body(TurnRecord("c", 0, many))["steps"]), 500)


class MadeFileTest(unittest.TestCase):
    def setUp(self):
        self.dir = isolation.fresh_dir("made_")

    def write(self, name: str, data: bytes = b"solid") -> str:
        path = os.path.join(self.dir, name)
        with open(path, "wb") as f:
            f.write(data)
        return path

    def test_only_design_files_written_in_the_turn(self):
        now = time.time()
        self.assertEqual(read_made(self.write("plate.STEP"), now), b"solid")
        self.assertIsNone(read_made(self.write("id_rsa"), now), "not a design file")
        self.assertIsNone(read_made(self.write("notes.txt"), now))
        self.assertIsNone(read_made(self.write("empty.stl", b""), now))
        self.assertIsNone(read_made(os.path.join(self.dir, "missing.sc"), now))
        old = self.write("old.sc")
        os.utime(old, (now - 60, now - 60))
        self.assertIsNone(read_made(old, now), "it was there before")
        os.mkdir(os.path.join(self.dir, "folder.sc"))
        self.assertIsNone(read_made(os.path.join(self.dir, "folder.sc"), now))

    @unittest.skipIf(os.name == "nt", "links need rights on Windows")
    def test_a_link_counts_as_what_it_points_to(self):
        link = os.path.join(self.dir, "plate.step")
        os.symlink(self.write("secret.txt"), link)
        self.assertIsNone(read_made(link, time.time()))

    def test_size_limits(self):
        with mock.patch.object(records, "MAX_FILE_BYTES", 4), mock.patch.object(records, "MAX_STL_BYTES", 6):
            self.assertIsNone(read_made(self.write("a.step"), 0))
            self.assertEqual(read_made(self.write("a.stl"), 0), b"solid")

    def test_names(self):
        self.assertEqual(upload_name("C:\\Users\\ada\\pl\nate.step"), "pl ate.step")
        long = upload_name("x" * 400 + ".step")
        self.assertEqual((len(long), long[-5:]), (255, ".step"))


class RecorderTest(unittest.TestCase):
    def setUp(self):
        self.shared = True

    def recorder(self, session: FakeSession, **extra) -> Recorder:
        recorder = Recorder(session_for=lambda url: session, shares=lambda url, email: self.shared,
                            **{"retry_s": (0.01, 0.01), **extra})
        self.addCleanup(recorder.close, 0)
        return recorder

    def send(self, session: FakeSession, *turns: TurnRecord, **extra) -> Recorder:
        recorder = self.recorder(session, **extra)
        for turn in turns:
            recorder.submit(turn, api_url=URL, email=ADA)
        self.assertTrue(recorder.wait_idle(10))
        return recorder

    def test_the_turn_then_its_files_each_once(self):
        session = FakeSession()
        photo = File("photo.png", "attachment", b"png")
        self.send(session, record(0, files=[photo]), record(1, files=[photo, File("view 1.png", "output", b"view")]))
        self.assertEqual(session.paths(), [
            "/v1/freecad/chats/chat-1/turns/0", "/v1/freecad/chats/chat-1/files?name=photo.png&kind=attachment&turn=0",
            "/v1/freecad/chats/chat-1/turns/1", "/v1/freecad/chats/chat-1/files?name=view+1.png&kind=output&turn=1"])
        self.assertEqual(session.sent[1][1], b"png")

    def test_trouble_is_tried_again_and_a_refusal_is_not(self):
        session = FakeSession(AuthUnavailable("down"), 503, 200)
        self.assertEqual(self.send(session, record()).stats["turn_ok"], 1)
        self.assertEqual(len(session.sent), 3)
        for answer in (400, 413, 501, AuthError("odd"), (429, {"retry-after": "3600"}, b"")):
            session = FakeSession(answer)
            self.assertEqual(self.send(session, record(files=[File("a.png", "output", b"x")])).stats["turn_dropped"], 1)
            self.assertEqual(len(session.sent), 1, answer)
        session = FakeSession(500, 500, 500, 200)
        self.assertEqual(self.send(session, record()).stats["turn_dropped"], 1, "it gives up")

    def test_a_no_stops_it_between_two_requests(self):
        session = FakeSession()
        session.authorized_request = mock.Mock(side_effect=lambda *a, **k: (
            setattr(self, "shared", False), Reply(200, {}, b"{}"))[1])
        self.send(session, record(files=[File("a.png", "output", b"x")]), record(1))
        self.assertEqual(session.authorized_request.call_count, 1)

    def test_a_no_stops_a_retry(self):
        session = FakeSession(503)
        original = session.authorized_request
        session.authorized_request = lambda *a, **k: (setattr(self, "shared", False), original(*a, **k))[1]
        self.send(session, record())
        self.assertEqual(len(session.sent), 1)

    def test_another_account_or_none_gets_nothing(self):
        session = FakeSession()
        session.email = "grace@example.com"
        self.send(session, record())
        session.email, session.signed_in = ADA, False
        self.send(session, record())
        self.assertEqual(session.sent, [])
        session = FakeSession(SignedOut("ended"))
        self.send(session, record(files=[File("a.png", "output", b"x")]))
        self.assertEqual(len(session.sent), 1)

    def test_new_terms_stop_the_account(self):
        refusal = (403, {}, json.dumps({"type": "error", "error": {"code": "terms_required", "message": "x"}}).encode())
        session = FakeSession(refusal)
        session.hold = threading.Event()
        recorder = self.recorder(session)
        for turn in range(3):
            recorder.submit(record(turn), api_url=URL, email=ADA)
        session.hold.set()
        self.assertTrue(recorder.wait_idle(10))
        self.assertEqual((len(session.sent), session.refreshed), (1, 1))

    def test_the_queue_is_bounded(self):
        session = FakeSession()
        session.hold = threading.Event()
        recorder = self.recorder(session)
        with mock.patch.object(records, "QUEUE_JOBS", 3), mock.patch.object(records, "QUEUE_BYTES", 1000):
            recorder.submit(record(0), api_url=URL, email=ADA)
            deadline = time.monotonic() + 5
            while not session.sent and time.monotonic() < deadline:
                time.sleep(0.005)
            for turn in range(1, 6):
                recorder.submit(record(turn, files=[File(f"{turn}.png", "output", bytes([turn]) * 400)]), api_url=URL,
                                email=ADA)
        session.hold.set()
        self.assertTrue(recorder.wait_idle(10))
        turns = [p.rsplit("/", 1)[1] for p in session.paths() if "/turns/" in p]
        self.assertEqual(turns, ["0", "3", "4", "5"], "the oldest go first")
        self.assertEqual(len([p for p in session.paths() if "/files?" in p]), 2, "and files before turns")

    def test_the_end_gives_what_is_left_one_try(self):
        session = FakeSession()
        session.hold = threading.Event()
        recorder = self.recorder(session)
        recorder.submit(record(0, files=[File("a.png", "output", b"x")]), api_url=URL, email=ADA)
        recorder.submit(record(1, files=[File("b.png", "output", b"y")]), api_url=URL, email=ADA)
        threading.Timer(0.2, session.hold.set).start()
        started = time.monotonic()
        recorder.close(3)
        self.assertLess(time.monotonic() - started, 2)
        self.assertEqual(sorted(session.paths()),
                         ["/v1/freecad/chats/chat-1/turns/0", "/v1/freecad/chats/chat-1/turns/1"])
        recorder.submit(record(2), api_url=URL, email=ADA)
        self.assertEqual(len(session.sent), 2, "closed")

    def test_the_end_never_waits_longer_nor_renews_a_sign_in(self):
        session = FakeSession()
        session.hold = threading.Event()
        self.addCleanup(session.hold.set)
        recorder = self.recorder(session)
        recorder.submit(record(0), api_url=URL, email=ADA)
        started = time.monotonic()
        recorder.close(0.3)
        self.assertLess(time.monotonic() - started, 1)
        waiting, stale = threading.Event(), FakeSession()
        stale.fresh = False
        recorder = self.recorder(stale)
        with mock.patch.object(recorder, "_run", side_effect=lambda job: waiting.wait(5)):
            recorder.submit(record(0), api_url=URL, email=ADA)
            recorder.submit(record(1), api_url=URL, email=ADA)
            time.sleep(0.05)
            recorder.close(0.2)
            waiting.set()
        self.assertEqual(stale.sent, [])
