"""sharing: the user's answer about sharing their chats (kept per account, never guessed), the ``/share`` command and
``oscar-solidcraft share``."""

import json
import os
import unittest
from unittest import mock

from oscar_solidcraft import identity, sharing
from oscar_solidcraft.auth import config
from support import isolation

URL = "https://app.originshape.design"
ADA = "ada@example.com"


class ChoiceTest(unittest.TestCase):
    def setUp(self):
        patcher = mock.patch.dict(os.environ, {"ORIGINSHAPE_HOME": isolation.fresh_dir("share_")})
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_no_answer_is_not_a_yes(self):
        self.assertIsNone(sharing.choice(URL, ADA))
        self.assertFalse(sharing.shares(URL, ADA))
        self.assertTrue(sharing.may_ask(URL, ADA))

    def test_an_answer_belongs_to_one_account_on_one_server(self):
        sharing.set_choice(URL, ADA, True)
        self.assertTrue(sharing.shares(URL, " ADA@example.com "))
        self.assertFalse(sharing.shares(URL, "grace@example.com"))
        self.assertFalse(sharing.shares("http://localhost:8210", ADA))
        self.assertTrue(sharing.may_ask(URL, "grace@example.com"))

    def test_a_no_is_kept_and_not_asked_again(self):
        sharing.set_choice(URL, ADA, True)
        sharing.set_choice(URL, ADA, False)
        self.assertIs(sharing.choice(URL, ADA), False)
        self.assertFalse(sharing.may_ask(URL, ADA))

    def test_other_words_ask_again(self):
        sharing.set_choice(URL, ADA, True)
        with mock.patch.object(sharing, "WORDING", sharing.WORDING + 1):
            self.assertFalse(sharing.shares(URL, ADA))
            self.assertTrue(sharing.may_ask(URL, ADA))

    def test_nobody_without_an_email(self):
        self.assertFalse(sharing.may_ask(URL, ""))
        with self.assertRaises(ValueError):
            sharing.set_choice(URL, "", True)

    def test_unreadable_settings_share_nothing(self):
        sharing.set_choice(URL, ADA, True)
        for content in ("not json", "[]", '{"share_chats": 1}', '{"share_chats": {"x": true}}'):
            with open(identity.settings_path(), "w", encoding="utf-8") as f:
                f.write(content)
            self.assertFalse(sharing.shares(URL, ADA), content)
        with open(identity.settings_path(), "w", encoding="utf-8") as f:
            json.dump({"share_chats": {sharing.account_key(URL, ADA): {"share": "yes", "wording": sharing.WORDING}}}, f)
        self.assertIsNone(sharing.choice(URL, ADA), "only true is a yes")

    def test_the_settings_file_keeps_the_server_and_holds_no_email(self):
        config.save_server("https://cad.example.com")
        sharing.set_choice(URL, ADA, True)
        self.assertEqual(config.saved_server(), "https://cad.example.com")
        config.save_server(None)
        self.assertTrue(sharing.shares(URL, ADA))
        with open(identity.settings_path(), encoding="utf-8") as f:
            self.assertNotIn("ada", f.read())
        if os.name != "nt":
            self.assertEqual(os.stat(identity.settings_path()).st_mode & 0o777, 0o600)


class CommandTest(unittest.TestCase):
    def setUp(self):
        patcher = mock.patch.dict(os.environ, {"ORIGINSHAPE_HOME": isolation.fresh_dir("share_")})
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_what_counts_as_the_command(self):
        def said(*texts):
            return sharing.command([{"type": "text", "text": t} for t in texts])

        self.assertEqual(said("/share on"), "on")
        self.assertEqual(said("  /Share  OFF \n"), "off")
        self.assertEqual(said("/share"), "")
        self.assertEqual(said("[The user interrupted your previous step.]\n\n/share off"), "off")
        for other in ("share on", "/share everything", "please /share on", "/sharedon", ""):
            self.assertIsNone(said(other), other)
        picture = {"type": "image", "data": "x"}
        self.assertEqual(sharing.command([picture, {"type": "text", "text": "/share off"}]), "off")
        self.assertIsNone(sharing.command("nonsense"))

    def test_it_says_how_it_stands(self):
        self.assertIn("Sign in", sharing.run_command("on", URL, ""))
        self.assertIn("not shared", sharing.run_command("", URL, ADA))
        self.assertIn("from now on", sharing.run_command("on", URL, ADA))
        self.assertIn("are shared", sharing.run_command("", URL, ADA))
        waiting = sharing.run_command("", URL, ADA, needs_terms=True, app_url="https://app.example.com")
        self.assertIn("once your account has accepted", waiting)
        self.assertIn("https://app.example.com", waiting)
        self.assertIn("not shared", sharing.run_command("off", URL, ADA))
        self.assertFalse(sharing.shares(URL, ADA))

    def test_an_answer_that_cannot_be_saved_says_so(self):
        with mock.patch.object(config, "save_settings", side_effect=PermissionError):
            self.assertIn("couldn't save", sharing.run_command("on", URL, ADA))
        self.assertFalse(sharing.shares(URL, ADA))

    def test_the_notice_says_what_and_what_for(self):
        for words in ("your messages", "files", "People at OriginShape can read", "never to train", "/share off"):
            self.assertIn(words, sharing.NOTICE)
