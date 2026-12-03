"""status: SolidCraft's status label and the signed-in marker, driven by real sign-in, account and sign-out events."""

import json
import os
import time
import unittest
from unittest import mock

from oscar_solidcraft import identity, status
from oscar_solidcraft.auth import account, config, discovery, keystore, session
from oscar_solidcraft.auth.account import AccountSnapshot
from oscar_solidcraft.auth.transport import TokenSet
from support import isolation
from support.fake_originshape import FakeOriginShape


class LabelTest(unittest.TestCase):
    def test_credits(self):
        self.assertEqual(status.format_credits(42.5), "42.5 credits")
        self.assertEqual(status.format_credits(42.0), "42 credits")
        self.assertEqual(status.format_credits(42.46), "42.5 credits")
        self.assertEqual(status.format_credits(1), "1 credit")
        self.assertEqual(status.format_credits(1234.56), "1,234.6 credits")
        self.assertEqual(status.format_credits(0), "0 credits")

    def test_the_label(self):
        snap = AccountSnapshot(status="approved", email="ada@example.com", credits_balance=42.5,
                               client_latest_version="0.1.1", client_min_version="0.1.1")
        self.assertEqual(status.label(snap, "0.1.1"), "ada@example.com · 42.5 credits")
        newer = AccountSnapshot(**{**snap.to_dict(), "client_latest_version": "0.2.0"})
        self.assertEqual(status.label(newer, "0.1.1"), "ada@example.com · 42.5 credits · update available")
        required = AccountSnapshot(**{**snap.to_dict(), "client_min_version": "0.2.0"})
        self.assertTrue(status.label(required, "0.1.1").endswith("· update required"))
        waiting = AccountSnapshot(status="waitlisted", email="b@example.com")
        self.assertEqual(status.label(waiting), "b@example.com · waiting for approval")
        self.assertEqual(status.label(None), status.SIGNED_OUT_LABEL)
        for text in (status.label(snap), status.label(waiting), status.label(None)):
            self.assertNotIn("auth", text.lower())

    def test_the_label_names_a_server_that_is_not_originshapes_own(self):
        snap = AccountSnapshot(status="approved", email="ada@example.com", credits_balance=42.5)
        self.assertEqual(status.label(snap, "0.1.1", api_url=config.DEFAULT_API_URL), "ada@example.com · 42.5 credits")
        self.assertEqual(status.label(snap, "0.1.1", api_url="https://oscar.example.com:8443/api"),
                         "ada@example.com · 42.5 credits · on oscar.example.com:8443")
        self.assertEqual(status.label(None, api_url="https://oscar.example.com"),
                         "Not signed in to OriginShape · on oscar.example.com")
        self.assertEqual(status.signed_out_label(config.DEFAULT_API_URL), status.SIGNED_OUT_LABEL)


class MarkerTest(unittest.TestCase):
    def setUp(self):
        for reset in (discovery.clear_cache, session.reset_sessions, keystore.reset_memory, account.clear_model_cache):
            reset()
            self.addCleanup(reset)
        home = isolation.fresh_dir("marker_")
        patcher = mock.patch.dict(os.environ, {"ORIGINSHAPE_HOME": home})
        patcher.start()
        self.addCleanup(patcher.stop)
        hook = mock.patch.object(session, "on_change", None)
        hook.start()
        self.addCleanup(hook.stop)
        status.install_hooks()
        self.fake = FakeOriginShape()
        self.addCleanup(self.fake.close)
        self.auth = session.get_session(self.fake.url)
        self.events: list[dict] = []
        status.add_listener(self.events.append)
        self.addCleanup(status.remove_listener, self.events.append)

    def sign_in(self, age: float = 0.0) -> TokenSet:
        data = self.fake.issue_tokens()
        tokens = TokenSet(data["access_token"], data["refresh_token"], 900, received_at=time.monotonic() - age)
        self.auth.complete_sign_in(tokens)
        return tokens

    def marker_text(self) -> str:
        with open(identity.marker_path(), encoding="utf-8") as f:
            return f.read()

    def test_written_on_sign_in_completed_by_the_account_and_removed_on_sign_out(self):
        tokens = self.sign_in()
        marker = status.read_marker()
        self.assertEqual(marker["api_url"], self.fake.url)
        first = marker["signed_in_at"]
        self.auth.account()
        marker = status.read_marker()
        self.assertEqual(marker["signed_in_at"], first, "the same sign-in")
        self.assertEqual(set(marker), {"api_url", "signed_in_at"})
        for secret in (tokens.access_token, tokens.refresh_token, "ada@example.com"):
            self.assertNotIn(secret, self.marker_text(), "no secret and no email: SolidCraft only checks it exists")
        if os.name != "nt":
            self.assertEqual(os.stat(identity.marker_path()).st_mode & 0o777, 0o600)
            self.assertEqual(os.stat(identity.app_dir()).st_mode & 0o777, 0o700)
        self.auth.sign_out()
        self.assertFalse(os.path.exists(identity.marker_path()))
        self.assertEqual([e["event"] for e in self.events], ["signed_in", "account", "signed_out"])

    def test_removed_when_the_server_ends_the_sign_in(self):
        tokens = self.sign_in(age=900)
        self.assertTrue(os.path.exists(identity.marker_path()))
        self.fake.grant_of(tokens.refresh_token).revoked = True
        with self.assertRaises(session.SignedOut):
            self.auth.access_token()
        self.assertFalse(os.path.exists(identity.marker_path()))

    def test_a_sign_out_from_another_server_leaves_it(self):
        self.sign_in()
        status.remove_marker("https://other.example.com")
        self.assertTrue(os.path.exists(identity.marker_path()))
        status.remove_marker(self.fake.url)
        self.assertFalse(os.path.exists(identity.marker_path()))
        status.remove_marker()   # nothing there: fine

    def test_a_broken_listener_never_breaks_signing_in(self):
        def broken(event):
            raise RuntimeError("boom")

        status.add_listener(broken)
        self.addCleanup(status.remove_listener, broken)
        self.sign_in()
        self.assertTrue(self.auth.has_session())
        with open(identity.marker_path(), encoding="utf-8") as f:
            self.assertEqual(json.load(f)["api_url"], self.fake.url)


if __name__ == "__main__":
    unittest.main()
