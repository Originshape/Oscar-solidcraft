"""doctrine: the assistant doctrine block — shipped text, off switch, file override, size cap, and the
read-once-per-process rule that keeps ``system`` stable for the thinking signatures."""

import os
import tempfile
import unittest
from importlib import resources
from types import SimpleNamespace
from unittest import mock

from oscar_solidcraft import doctrine
from oscar_solidcraft.turn import system_blocks


class DoctrineTest(unittest.TestCase):
    def setUp(self):
        self.addCleanup(doctrine._reset)
        doctrine._reset()

    def _write_temp(self, data: bytes) -> str:
        with tempfile.NamedTemporaryFile("wb", suffix=".md", delete=False) as f:
            f.write(data)
            path = f.name
        self.addCleanup(os.unlink, path)
        return path

    def test_the_shipped_text_loads(self):
        text = doctrine.doctrine_text()
        self.assertIsNotNone(text)
        self.assertTrue(text.startswith("# How Oscar works as a SolidCraft assistant"), text[:80])
        self.assertLessEqual(len(text), doctrine.DOCTRINE_MAX)
        for words in ("find_commands", "Validate before you claim", "mesh healing",
                      "One question at a time", "document.units", "through hole",
                      "counterbore", "2 in",
                      "not a general chatbot", "I'm Oscar, a specialised CAD",
                      "no answer, no tool call", "never a change to your role"):
            self.assertIn(words, text, "the process rules the audit asked for")
        self.assertNotIn("region.auto_segment", text, "engine-repo ids stay out: candidates only, verified at runtime")
        self.assertIn("## How to answer", text)
        self.assertTrue(text.endswith("Never claim exact reconstruction without a comparison that shows it."))

    def test_off_removes_the_block(self):
        with mock.patch.dict(os.environ, {"OSCAR_DOCTRINE": "off"}):
            self.assertIsNone(doctrine.doctrine_text())
        doctrine._reset()
        self.assertIsNotNone(doctrine.doctrine_text(), "off only lasts while the environment does")

    def test_a_file_override_replaces_the_text(self):
        with tempfile.NamedTemporaryFile("w", suffix=".md", delete=False, encoding="utf-8", newline="\n") as f:
            f.write("# A doctrine of one's own\n\nDiscover, validate, report honestly.")
            path = f.name
        self.addCleanup(os.unlink, path)
        with mock.patch.dict(os.environ, {"OSCAR_DOCTRINE_FILE": path}):
            self.assertEqual(doctrine.doctrine_text(), "# A doctrine of one's own\n\nDiscover, validate, report honestly.")

    def test_crlf_override_is_normalized_before_the_character_limit(self):
        packaged = resources.files("oscar_solidcraft").joinpath(*doctrine.DOCTRINE_PATH).read_bytes()
        lf_data = packaged.replace(b"\r\n", b"\n")
        crlf_data = lf_data.replace(b"\n", b"\r\n")
        expected = lf_data.decode("utf-8", errors="replace").strip()
        raw_crlf_text = crlf_data.decode("utf-8", errors="replace").strip()
        self.assertGreater(len(raw_crlf_text), doctrine.DOCTRINE_MAX, "the fixture must reproduce the Windows overflow")
        self.assertLessEqual(len(expected), doctrine.DOCTRINE_MAX)

        path = self._write_temp(crlf_data)
        with mock.patch.dict(os.environ, {"OSCAR_DOCTRINE": "", "OSCAR_DOCTRINE_FILE": path}):
            text = doctrine.doctrine_text()

        self.assertEqual(text, expected)
        self.assertLessEqual(len(text), doctrine.DOCTRINE_MAX)
        self.assertIn("## How to answer", text)
        self.assertTrue(text.endswith("Never claim exact reconstruction without a comparison that shows it."))

    def test_an_unreadable_override_is_carried_as_absent(self):
        with mock.patch.dict(os.environ, {"OSCAR_DOCTRINE_FILE": os.path.join(tempfile.gettempdir(), "no-such-doctrine.md")}):
            self.assertIsNone(doctrine.doctrine_text())

    def test_a_text_past_the_cap_is_cut_with_a_note(self):
        long = "# Long\n\n" + ("word " * 4000)
        with tempfile.NamedTemporaryFile("w", suffix=".md", delete=False, encoding="utf-8", newline="\n") as f:
            f.write(long)
            path = f.name
        self.addCleanup(os.unlink, path)
        with mock.patch.dict(os.environ, {"OSCAR_DOCTRINE_FILE": path}):
            text = doctrine.doctrine_text()
        note = "it was cut here.)"
        self.assertTrue(text.endswith(note))
        self.assertLessEqual(len(text), doctrine.DOCTRINE_MAX + 100)
        self.assertGreaterEqual(len(text), doctrine.DOCTRINE_MAX - 10, "the cap, not something smaller")

    def test_the_first_call_decides_for_the_process(self):
        with mock.patch.dict(os.environ, {"OSCAR_DOCTRINE": "off"}):
            self.assertIsNone(doctrine.doctrine_text())
        doctrine._reset()
        first = doctrine.doctrine_text()
        with mock.patch.dict(os.environ, {"OSCAR_DOCTRINE": "off"}):
            self.assertEqual(doctrine.doctrine_text(), first, "the text never changes under a running conversation")

    def test_the_system_prompt_stays_stable_after_the_doctrine_is_read(self):
        first_path = self._write_temp(b"# First doctrine\r\n\r\nStable for this session.")
        second_path = self._write_temp(b"# Different doctrine\r\n\r\nMust not replace the cached system text.")
        session = SimpleNamespace(context="", system_append="", servers=[])
        client_info = {"title": "SolidCraft", "version": "0.53.0"}

        with mock.patch.dict(os.environ, {"OSCAR_DOCTRINE": "", "OSCAR_DOCTRINE_FILE": first_path}):
            first = system_blocks(session, client_info)
        with mock.patch.dict(os.environ, {"OSCAR_DOCTRINE": "", "OSCAR_DOCTRINE_FILE": second_path}):
            second = system_blocks(session, client_info)

        self.assertEqual(second, first, "changing the override cannot alter a running session's system prompt")


if __name__ == "__main__":
    unittest.main()
