"""oscar_solidcraft.auth.loopback: the browser sign-in (authorization code + PKCE + a 127.0.0.1 redirect) against the fake
OriginShape API. The test plays the browser: it GETs the authorize URL and follows the redirect to the listener.

Covered: success (the fake verifies PKCE for real), the authorize URL, state mismatch, access_denied, a failed code
exchange, timeout, cancel, exactly one callback, nothing but GET /callback served, the listener always closed, and
no request line ever printed. Ported from Oscar for FreeCAD (tests/test_auth_loopback.py). Pure python (stdlib + requests).
Added here: forged callbacks do not end the sign-in, a Host is required, and oversized, slow or numerous requests are
dropped without a word on stderr.
"""

import contextlib
import io
import json
import os
import socket
import sys
import threading
import time
import unittest
from unittest import mock
from urllib.parse import parse_qs, urlsplit

import requests

from oscar_solidcraft import browser
from oscar_solidcraft.auth import discovery, loopback, pkce
from oscar_solidcraft.auth.transport import (AuthError, AuthUnavailable, SignInCancelled, SignInDeclined,
                                  SignInTimedOut, TokenSet)
from support import isolation
from support.fake_originshape import FakeOriginShape, follow_authorize


def _port_open(port: int) -> bool:
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=0.5):
            return True
    except OSError:
        return False


def _closed_port() -> int:
    """A loopback port nothing listens on (bound, then released)."""
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class LoopbackCase(unittest.TestCase):
    def setUp(self):
        discovery.clear_cache()
        self.addCleanup(discovery.clear_cache)
        self.fake = FakeOriginShape()
        self.addCleanup(self.fake.close)
        self.opened: list[str] = []
        self.flow = loopback.LoopbackSignIn(self.fake.url, open_browser=self.opened.append, device_name="Test Box")
        self.addCleanup(self.flow.close)

    def browse_in_background(self, url: str | None = None) -> dict:
        """Play the browser on a thread (the callback answers only once wait() has decided)."""
        out: dict = {}
        target = url or self.flow.prepare()

        def run():
            try:
                out["response"] = follow_authorize(target)
            except Exception as e:  # noqa: BLE001 - the assertion happens in the test
                out["error"] = e

        thread = threading.Thread(target=run, daemon=True)
        thread.start()
        out["thread"] = thread
        return out

    def finish(self, browser: dict) -> requests.Response:
        browser["thread"].join(10)
        self.assertNotIn("error", browser, browser.get("error"))
        return browser["response"]

    def assertResult(self, response: requests.Response, result: str) -> None:
        """The callback sends the browser on to the website's result page, naming only the app and the outcome."""
        self.assertEqual(response.status_code, 303)
        self.assertEqual(response.headers["Location"],
                         f"{self.flow.api_url}/device/done?app=solidcraft&result={result}")
        self.assertEqual(response.content, b"")


class SuccessTest(LoopbackCase):
    def test_a_full_sign_in(self):
        url = self.flow.prepare()
        browser = self.browse_in_background(url)
        tokens = self.flow.wait(threading.Event(), timeout=10)
        page = self.finish(browser)
        self.assertIsInstance(tokens, TokenSet)
        self.assertTrue(tokens.access_token.startswith("fake-at-"))
        self.assertTrue(tokens.refresh_token.startswith("fake-rt-"))
        self.assertEqual(tokens.expires_in, 900)
        self.assertEqual(self.fake.counts["token:authorization_code"], 1)
        self.assertEqual(self.fake.grant_of(tokens.refresh_token).device_name, "Test Box")
        # the tab ends on the app, not on 127.0.0.1: a 303 that carries the outcome, never the code or the state;
        # never cached, and no Referer (this address holds the code) goes with it
        self.assertResult(page, "signed-in")
        location = page.headers["Location"]
        self.assertNotIn(self.flow._state, location)
        self.assertNotIn("code", location)
        self.assertEqual(page.headers["Cache-Control"], "no-store")
        self.assertEqual(page.headers["Referrer-Policy"], "no-referrer")
        self.assertFalse(_port_open(self.flow.port), "the listener is closed after the sign-in")

    def test_the_authorize_url(self):
        url = self.flow.prepare()
        self.assertEqual(self.flow.prepare(), url, "prepare() is idempotent")
        parts = urlsplit(url)
        self.assertEqual(f"{parts.scheme}://{parts.netloc}{parts.path}", self.fake.url + "/oauth/authorize")
        query = {k: v[0] for k, v in parse_qs(parts.query).items()}
        self.assertEqual(query["response_type"], "code")
        self.assertEqual(query["client_id"], "oscar-solidcraft")
        self.assertEqual(query["redirect_uri"], f"http://127.0.0.1:{self.flow.port}/callback")
        self.assertEqual(query["scope"], "oscar:chat oscar:account offline_access")
        self.assertEqual(query["code_challenge_method"], "S256")
        self.assertEqual(query["code_challenge"], pkce.challenge(self.flow._verifier))
        self.assertEqual(query["state"], self.flow._state)
        self.assertEqual(query["device_name"], "Test Box")
        self.assertNotIn(self.flow._verifier, url, "the verifier never travels through the browser")
        self.assertEqual(self.fake.calls, [], "prepare() makes no request")

    def test_the_result_page_is_on_the_app_the_server_names(self):
        app = self.fake.url.replace("127.0.0.1", "localhost")   # a local stack: the web app apart from the API
        self.fake.metadata_overrides = {"originshape": {**self.fake._metadata()["originshape"], "app_origin": app}}
        browser = self.browse_in_background()
        self.assertTrue(self.flow.wait(threading.Event(), timeout=10).access_token)
        page = self.finish(browser)
        self.assertEqual(page.status_code, 303)
        self.assertEqual(page.headers["Location"], f"{app}/device/done?app=solidcraft&result=signed-in")

    def test_the_result_page_is_only_ever_the_fixed_page_on_the_app_origin(self):
        # A path, query or fragment in the metadata's app_origin is dropped; an unknown outcome becomes "failed".
        app = "https://app.example.com/evil/path?next=https://elsewhere.example#frag"
        self.fake.metadata_overrides = {"originshape": {**self.fake._metadata()["originshape"], "app_origin": app}}
        discovery.fetch(self.fake.url)
        self.assertEqual(self.flow.result_url(loopback.SIGNED_IN),
                         "https://app.example.com/device/done?app=solidcraft&result=signed-in")
        self.assertEqual(self.flow.result_url("<script>"),
                         "https://app.example.com/device/done?app=solidcraft&result=failed")

    def test_the_result_page_names_the_app_and_each_outcome_in_one_query(self):
        # The website reads both ?app= and ?result= (one query string, built with urlencode: never "?app=..?result=").
        outcomes = (loopback.SIGNED_IN, loopback.PENDING, loopback.ALREADY, loopback.ENDED, loopback.DECLINED,
                    loopback.CANCELLED, loopback.MISMATCH, loopback.FAILED)
        for outcome in outcomes:
            location = self.flow.result_url(outcome)
            self.assertEqual(location, f"{self.fake.url}/device/done?app=solidcraft&result={outcome}", outcome)
            self.assertEqual(location.count("?"), 1)
            self.assertEqual(parse_qs(urlsplit(location).query), {"app": ["solidcraft"], "result": [outcome]})
        app = "https://app.example.com/"   # the metadata's app origin, with a trailing slash
        self.fake.metadata_overrides = {"originshape": {**self.fake._metadata()["originshape"], "app_origin": app}}
        discovery.fetch(self.fake.url)
        self.assertEqual(self.flow.result_url(loopback.DECLINED),
                         "https://app.example.com/device/done?app=solidcraft&result=declined")

    def test_the_discovered_authorize_endpoint_is_used_when_cached(self):
        web = self.fake.url.replace("127.0.0.1", "localhost") + "/oauth/authorize"   # another origin, same fake
        self.fake.metadata_overrides = {"authorization_endpoint": web}
        discovery.fetch(self.fake.url)
        url = self.flow.prepare()
        self.assertTrue(url.startswith(web + "?"), url)
        browser = self.browse_in_background(url)
        self.assertTrue(self.flow.wait(threading.Event(), timeout=10).access_token)
        self.assertResult(self.finish(browser), "signed-in")

    def test_open_uses_the_given_opener_and_reports_failure(self):
        self.assertTrue(self.flow.open())
        self.assertEqual(self.opened, [self.flow.authorize_url])

        def broken(url):
            raise RuntimeError("no browser")

        flow = loopback.LoopbackSignIn(self.fake.url, open_browser=broken)
        self.addCleanup(flow.close)
        self.assertFalse(flow.open())
        flow2 = loopback.LoopbackSignIn(self.fake.url, open_browser=lambda url: False)
        self.addCleanup(flow2.close)
        self.assertFalse(flow2.open())

    def test_the_default_device_name_is_a_short_hostname(self):
        with mock.patch.object(socket, "gethostname", return_value="Ada's-MacBook-Pro.local"):
            self.assertEqual(loopback.short_hostname(), "Ada's-MacBook-Pro")
        with mock.patch.object(socket, "gethostname", return_value="<script>.example"):
            self.assertEqual(loopback.short_hostname(), "script")
        with mock.patch.object(socket, "gethostname", side_effect=OSError):
            self.assertEqual(loopback.short_hostname(), "SolidCraft")
        self.assertEqual(loopback.clean_device_name("x" * 100), "x" * 64)

    def test_nothing_is_printed(self):
        stderr, stdout = io.StringIO(), io.StringIO()
        with mock.patch.object(sys, "stderr", stderr), mock.patch.object(sys, "stdout", stdout):
            browser = self.browse_in_background()
            self.flow.wait(threading.Event(), timeout=10)
            self.finish(browser)
        self.assertEqual(stderr.getvalue() + stdout.getvalue(), "", "a request line (with the code) was printed")


class FailureTest(LoopbackCase):
    def test_a_state_mismatch_is_refused_and_no_code_is_exchanged(self):
        # An answer with another state is not this sign-in's: the page says so, no code is exchanged, and the sign-in
        # goes on waiting for its own answer (here none comes, so it times out).
        self.fake.authorize_state = "forged-state"
        browser = self.browse_in_background()
        with self.assertRaises(SignInTimedOut):
            self.flow.wait(threading.Event(), timeout=1.5)
        self.assertResult(self.finish(browser), "mismatch")
        self.assertEqual(self.fake.counts["token:authorization_code"], 0)
        self.assertFalse(_port_open(self.flow.port))

    def test_a_missing_state_is_a_mismatch(self):
        self.flow.prepare()
        answer = requests.get(f"http://127.0.0.1:{self.flow.port}/callback?code=abcdefghijkl", allow_redirects=False,
                              timeout=5)
        self.assertResult(answer, "mismatch")
        with self.assertRaises(SignInTimedOut):
            self.flow.wait(threading.Event(), timeout=0.5)
        self.assertEqual(self.fake.counts["token:authorization_code"], 0)

    def test_forged_callbacks_do_not_use_up_the_sign_in(self):
        """A web page probing local ports, or another local process, can reach the listener but cannot know the
        state: its answers are turned away and the real browser's answer still signs in."""
        self.flow.prepare()
        base = f"http://127.0.0.1:{self.flow.port}/callback"
        for query in ("?code=forgedcode1&state=guess", "?code=forgedcode1", "?error=access_denied&state=x",
                      f"?code=forgedcode1&state={self.flow._state[:-1]}"):
            forged = requests.get(base + query, allow_redirects=False, timeout=5)
            self.assertResult(forged, "mismatch")
        browser = self.browse_in_background()
        self.assertTrue(self.flow.wait(threading.Event(), timeout=10).access_token)
        self.assertResult(self.finish(browser), "signed-in")
        self.assertEqual(self.fake.counts["token:authorization_code"], 1, "only the real code was exchanged")

    def test_access_denied_is_a_clean_decline(self):
        self.fake.authorize_decision = "deny"
        browser = self.browse_in_background()
        with self.assertRaises(SignInDeclined) as ctx:
            self.flow.wait(threading.Event(), timeout=10)
        self.assertEqual(ctx.exception.code, "declined")
        self.assertIn("declined", str(ctx.exception))
        self.assertResult(self.finish(browser), "declined")
        self.assertEqual(self.fake.counts["token:authorization_code"], 0)

    def test_a_suspended_account_is_told_so_not_declined(self):
        """The consent page sends a suspended account back with access_denied / account_suspended (audit 2026-10-28:
        the page was a dead end and Oscar waited out its timeout)."""
        self.flow.prepare()
        url = (f"http://127.0.0.1:{self.flow.port}/callback?error=access_denied&error_description=account_suspended"
               f"&state={self.flow._state}")
        browser = self.browse_in_background(url)
        with self.assertRaises(AuthError) as ctx:
            self.flow.wait(threading.Event(), timeout=10)
        self.assertEqual(ctx.exception.code, "suspended")
        self.assertIn("suspended", str(ctx.exception))
        self.assertNotIsInstance(ctx.exception, SignInDeclined)
        browser["thread"].join(10)

    def test_another_authorize_error_is_reported_by_code(self):
        self.flow.prepare()
        url = (f"http://127.0.0.1:{self.flow.port}/callback?error=invalid_request&error_description=bad"
               f"&state={self.flow._state}")
        browser = self.browse_in_background(url)
        with self.assertRaises(AuthError) as ctx:
            self.flow.wait(threading.Event(), timeout=10)
        self.assertEqual(ctx.exception.code, "invalid_request")
        browser["thread"].join(10)

    def test_a_repeated_parameter_is_malformed(self):
        self.flow.prepare()
        state = self.flow._state
        url = f"http://127.0.0.1:{self.flow.port}/callback?code=abcdefghijkl&state={state}&state={state}"
        browser = self.browse_in_background(url)
        with self.assertRaises(AuthError) as ctx:
            self.flow.wait(threading.Event(), timeout=10)
        self.assertEqual(ctx.exception.code, "bad_response")
        browser["thread"].join(10)

    def test_a_refused_code_exchange_fails_the_sign_in_and_the_page_says_so(self):
        self.fake.fail("/oauth/token", 400, {"error": "invalid_grant", "error_description": "code expired"})
        browser = self.browse_in_background()
        with self.assertRaises(AuthError) as ctx:
            self.flow.wait(threading.Event(), timeout=10)
        self.assertEqual(ctx.exception.code, "invalid_grant")
        # the reason (an expired code) stays with Oscar; the browser learns only that it failed
        self.assertResult(self.finish(browser), "failed")

    def test_timeout(self):
        start = time.monotonic()
        with self.assertRaises(SignInTimedOut):
            self.flow.wait(threading.Event(), timeout=0.3)
        self.assertLess(time.monotonic() - start, 2.0)
        self.assertFalse(_port_open(self.flow.port), "the listener is closed after a timeout")

    def test_an_unreachable_server_ends_the_wait_at_once(self):
        flow = loopback.LoopbackSignIn(f"http://127.0.0.1:{_closed_port()}", open_browser=lambda url: True)
        self.addCleanup(flow.close)
        flow.prepare()
        port = flow.port
        start = time.monotonic()
        with self.assertRaises(AuthUnavailable):
            flow.wait(threading.Event(), timeout=30)
        self.assertLess(time.monotonic() - start, 5.0)
        self.assertFalse(_port_open(port), "the listener is closed when the server cannot be reached")

    def test_cancel(self):
        cancelled = threading.Event()
        self.flow.prepare()
        port = self.flow.port
        self.assertTrue(_port_open(port))
        threading.Timer(0.2, cancelled.set).start()
        start = time.monotonic()
        with self.assertRaises(SignInCancelled):
            self.flow.wait(cancelled, timeout=30)
        self.assertLess(time.monotonic() - start, 1.5)
        self.assertFalse(_port_open(port), "the listener is closed after a cancel")

    def test_cancel_during_the_code_exchange_revokes_the_new_grant(self):
        cancelled = threading.Event()
        self.fake.delays["/oauth/token"] = 0.4
        browser = self.browse_in_background()

        def cancel_once_exchanging():
            deadline = time.monotonic() + 5
            while not self.fake.calls_to("/oauth/token") and time.monotonic() < deadline:
                time.sleep(0.01)
            cancelled.set()

        threading.Thread(target=cancel_once_exchanging, daemon=True).start()
        with self.assertRaises(SignInCancelled):
            self.flow.wait(cancelled, timeout=10)
        browser["thread"].join(10)
        self.assertEqual(self.fake.counts["revoke"], 1)
        self.assertTrue(all(grant.revoked for grant in self.fake.grants.values()))

    def test_a_finished_flow_cannot_be_reused(self):
        with self.assertRaises(SignInTimedOut):
            self.flow.wait(None, timeout=0.05)
        with self.assertRaises(AuthError) as ctx:
            self.flow.prepare()
        self.assertEqual(ctx.exception.code, "finished")
        with self.assertRaises(AuthError):
            self.flow.wait(threading.Event(), timeout=1)

    def test_close_without_waiting_releases_the_port(self):
        self.flow.prepare()
        port = self.flow.port
        self.assertTrue(_port_open(port))
        self.flow.close()
        self.assertFalse(_port_open(port))
        self.flow.close()   # idempotent

    def test_a_listener_nobody_waits_for_closes_itself(self):
        with mock.patch.object(loopback, "LISTENER_MAX_S", 0.2):
            flow = loopback.LoopbackSignIn(self.fake.url, open_browser=lambda url: True)
            flow.prepare()
            port = flow.port
            deadline = time.monotonic() + 3
            while _port_open(port) and time.monotonic() < deadline:
                time.sleep(0.05)
            self.assertFalse(_port_open(port))
            with self.assertRaises(AuthError) as ctx:
                flow.wait(threading.Event(), timeout=5)
            self.assertEqual(ctx.exception.code, "finished")

    def test_a_wait_in_progress_ends_when_the_listener_closes_itself(self):
        with mock.patch.object(loopback, "LISTENER_MAX_S", 0.3):
            flow = loopback.LoopbackSignIn(self.fake.url, open_browser=lambda url: True)
            flow.prepare()
            start = time.monotonic()
            with self.assertRaises(SignInCancelled):
                flow.wait(threading.Event(), timeout=30)
            self.assertLess(time.monotonic() - start, 3.0)


class BrowserOpenerTest(unittest.TestCase):
    """The opener starts no shell, passes the URL as one argument, and opens nothing but an http(s) page."""

    def test_only_web_urls_are_opened_and_always_as_one_argument(self):
        log = os.path.join(isolation.fresh_dir("browser_"), "argv.json")
        # (no ":" in it: BROWSER may list several commands separated by os.pathsep)
        recorder = (f"{sys.executable} -c \"import sys,json; sys.argv.pop(0); p = sys.argv.pop(0); "
                    f"open(p,'w').write(json.dumps(sys.argv))\" {log}")
        with mock.patch.dict(os.environ, {"BROWSER": recorder}):
            for bad in ("file:///etc/passwd", "javascript:alert(1)", "-a Calculator", "https://ok.example/ x",
                        "https://ok.example/\n", "", "smb://host/share", "https:///nohost"):
                self.assertFalse(browser.open_detached(bad), bad)
            self.assertFalse(os.path.exists(log), "nothing was started for any of them")
            url = "https://app.example.com/oauth/authorize?a=1&b=$(touch%20pwned);x`y`"
            self.assertTrue(browser.open_detached(url))
            deadline = time.monotonic() + 10
            while not os.path.exists(log) and time.monotonic() < deadline:
                time.sleep(0.05)
            time.sleep(0.1)
            with open(log, encoding="utf-8") as f:
                self.assertEqual(json.load(f), [url], "one argument, exactly the URL, no shell")


class ListenerSurfaceTest(LoopbackCase):
    def test_only_get_callback_is_served(self):
        self.flow.prepare()
        base = f"http://127.0.0.1:{self.flow.port}"
        for path in ("/", "/favicon.ico", "/callback/x", "/callbackx", "/oauth/token", "/../etc/passwd"):
            self.assertEqual(requests.get(base + path, timeout=5).status_code, 404, path)
        for method in ("POST", "PUT", "DELETE", "PATCH", "OPTIONS", "HEAD"):
            self.assertEqual(requests.request(method, base + "/callback", timeout=5).status_code, 404, method)
        # another Host (a DNS-rebinding page) is not answered either
        response = requests.get(base + "/callback?code=x&state=y", headers={"Host": "evil.example.com"}, timeout=5)
        self.assertEqual(response.status_code, 404)
        # none of these used up the one callback: the real sign-in still works
        browser = self.browse_in_background()
        self.assertTrue(self.flow.wait(threading.Event(), timeout=10).access_token)
        self.assertResult(self.finish(browser), "signed-in")

    def test_exactly_one_callback_is_accepted(self):
        url = self.flow.prepare()
        first = self.browse_in_background(url)
        deadline = time.monotonic() + 5
        while self.flow._accepting and time.monotonic() < deadline:   # the first answer is in, wait() has not run
            time.sleep(0.01)
        second = requests.get(f"http://127.0.0.1:{self.flow.port}/callback?code=other-code-1&state={self.flow._state}",
                              allow_redirects=False, timeout=5)
        self.assertResult(second, "already-used")
        tokens = self.flow.wait(threading.Event(), timeout=10)
        self.assertResult(self.finish(first), "signed-in")
        self.assertTrue(tokens.access_token)
        self.assertEqual(self.fake.counts["token:authorization_code"], 1)

    def raw(self, data: bytes, *, read: bool = True) -> bytes:
        """Send ``data`` on a fresh connection to the listener; what came back (b"" when it was dropped)."""
        with socket.create_connection(("127.0.0.1", self.flow.port), timeout=5) as conn:
            try:
                conn.sendall(data)
            except OSError:
                return b""
            if not read:
                return b""
            chunks = []
            with contextlib.suppress(OSError):
                while True:
                    chunk = conn.recv(65536)
                    if not chunk:
                        break
                    chunks.append(chunk)
            return b"".join(chunks)

    def test_a_request_without_a_host_is_refused(self):
        self.flow.prepare()
        answer = self.raw(f"GET /callback?code=abcdefghijkl&state={self.flow._state} HTTP/1.0\r\n\r\n".encode())
        self.assertTrue(answer.startswith(b"HTTP/1.0 404"), answer[:40])
        self.assertTrue(self.flow._accepting, "the one callback is still unused")

    def test_nothing_a_client_sends_is_reflected(self):
        self.flow.prepare()
        answer = self.raw(f"FROB<script>x</script> /callback HTTP/1.0\r\nHost: 127.0.0.1:{self.flow.port}\r\n\r\n"
                          .encode())
        self.assertTrue(answer.startswith(b"HTTP/1.0 "), answer[:40])
        self.assertNotIn(b"FROB", answer)
        self.assertNotIn(b"script>x", answer)

    def test_oversized_and_slow_requests_are_dropped_quietly(self):
        stderr = io.StringIO()
        with mock.patch.object(sys, "stderr", stderr), mock.patch.object(loopback, "REQUEST_DEADLINE_S", 0.5):
            flow = loopback.LoopbackSignIn(self.fake.url, open_browser=lambda url: True)
            self.addCleanup(flow.close)
            flow.prepare()
            self.flow = flow
            big = (f"GET /callback HTTP/1.0\r\nHost: 127.0.0.1:{flow.port}\r\n".encode()
                   + b"X-Pad: " + b"a" * (loopback.MAX_REQUEST_BYTES + 10) + b"\r\n\r\n")
            self.assertEqual(self.raw(big), b"", "an oversized request gets no answer")
            start = time.monotonic()
            with socket.create_connection(("127.0.0.1", flow.port), timeout=5) as conn:
                conn.sendall(b"GET /callback HTTP/1.0\r\n")   # ... and never finishes its headers
                with contextlib.suppress(OSError):
                    while conn.recv(1024):
                        pass
            self.assertLess(time.monotonic() - start, 3.0, "a slow client is dropped at the deadline")
            self.assertTrue(flow._accepting)
            browser = self.browse_in_background(flow.prepare())
            self.assertTrue(flow.wait(threading.Event(), timeout=10).access_token)
            self.finish(browser)
        self.assertEqual(stderr.getvalue(), "", "no traceback or request line on stderr")

    def test_a_flood_of_idle_connections_is_capped(self):
        self.flow.prepare()
        idle = [socket.create_connection(("127.0.0.1", self.flow.port), timeout=5)
                for _ in range(loopback.MAX_CONNECTIONS)]
        self.addCleanup(lambda: [c.close() for c in idle])
        time.sleep(0.3)
        extra = socket.create_connection(("127.0.0.1", self.flow.port), timeout=5)
        self.addCleanup(extra.close)
        extra.settimeout(3)
        self.assertEqual(extra.recv(1024), b"", "a connection past the cap is closed at once")

    def test_the_listener_binds_loopback_only(self):
        self.flow.prepare()
        thread_names = [t.name for t in threading.enumerate() if t.name == "oscar-signin-listener"]
        self.assertTrue(thread_names)
        self.assertTrue(all(t.daemon for t in threading.enumerate() if t.name == "oscar-signin-listener"))
        self.assertTrue(self.flow.redirect_uri.startswith("http://127.0.0.1:"))


if __name__ == "__main__":
    unittest.main()
