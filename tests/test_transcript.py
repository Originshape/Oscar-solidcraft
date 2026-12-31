"""transcript: what a shared chat's copy says about a message: its text and files, tool calls in plain words, and only
the files SolidCraft itself says it wrote."""

import base64
import json
import os
import unittest

from oscar_solidcraft import tools
from oscar_solidcraft.transcript import (LINE_CHARS, MAX_PICTURES, Transcript, design_name, layout, message_parts,
                                         step_script, step_title, title_of, written_files)
from support.fake_mcp import PNG_2X2


WORK = os.path.abspath(os.sep + "w")   # a full path on Windows too, where it needs its drive


def full(name: str) -> str:
    return os.path.join(WORK, name)


def answer(value, **extra) -> dict:
    return {"content": [{"type": "text", "text": json.dumps(value)}], **extra}


class StepTest(unittest.TestCase):
    def test_titles_in_plain_words(self):
        batch = {"commands": [{"command": "solid.box", "params": {"length": 4}}, {"command": "solid.fillet"}]}
        cases = [
            ("batch", batch, "Run 2 commands: solid.box, solid.fillet"),
            ("batch", {"commands": [{"command": f"c{n}"} for n in range(9)]},
             "Run 9 commands: c0, c1, c2, c3, c4, c5, …"),
            ("batch", {"commands": "nonsense"}, "Batch"),
            ("call_command", {"id": "solid.hole", "params": {}}, "Run solid.hole"),
            ("execute", {"command": "solid.box"}, "Run solid.box"),
            ("set_parameter", {"name": "L", "value": 40}, "Set L to 40"),
            ("export", {"path": "C:\\Users\\ada\\plate.step"}, "Export plate.step"),
            ("inspect_design", {}, "Look at the design"),
            ("find_commands", {"query": "fillet"}, "Look up commands: fillet"),
            ("oscar_guide", {"name": "fillets"}, "Read Oscar's guide: fillets"),
            ("some_new_tool", {"a": 1}, "Some new tool"),
        ]
        for name, arguments, expected in cases:
            self.assertEqual(step_title(name, arguments), expected)

    def test_one_command_per_line(self):
        self.assertEqual(step_script("batch", {"verbose": False, "dry_run": True, "commands": [
            {"command": "solid.box", "params": {"length": "L/2"}}, {"command": "sketch.finish", "params": {}}]}),
            '# {"dry_run": true}\nsolid.box {"length": "L/2"}\nsketch.finish')
        self.assertEqual(step_script("call_command", {"id": "solid.box", "params": {"length": 4}}),
                         'solid.box {"length": 4}')
        self.assertEqual(step_script("measure", {"bodies": ["Plate"]}), '{"bodies": ["Plate"]}')
        self.assertEqual(step_script("measure", {}), "")
        self.assertEqual(step_script("oscar_guide", {"name": "fillets"}), "")


class ResultTest(unittest.TestCase):
    def test_a_result_is_laid_out_to_be_read(self):
        body = {"area_mm2": 10488.0, "bbox": {"max": [40.0, 60.0, 40.0], "min": [0.0, 0.0, 0.0]}, "closed": True,
                "center_of_mass": [12.189, 30.0, 12.189], "face_types": {"plane": 8}, "name": "Körper"}
        result = {"bodies": [body], "body_count": 1}
        text = layout(result)
        self.assertEqual(json.loads(text), result)
        self.assertLessEqual(max(map(len, text.splitlines())), LINE_CHARS)
        self.assertEqual(len(text.splitlines()), 10)
        self.assertIn('"bbox": {"max": [40.0, 60.0, 40.0], "min": [0.0, 0.0, 0.0]}', text)
        for value in ({}, [], {"a": "x" * 300}, [["y" * 90] * 3] * 2, list(range(300)), {"a": {"b": ["z" * 50] * 4}}):
            self.assertEqual(json.loads(layout(value)), value)

        t = Transcript()
        for content, detail in ((json.dumps({"ok": True, "n": [1, 2]}, indent=2), '{"ok": true, "n": [1, 2]}'),
                                ("{not json", "{not json"), ("[" * 50_000, "[" * 50_000), ("3 bodies", "3 bodies")):
            raw = {"content": [{"type": "text", "text": content}]}
            step = t.step("measure", {})
            t.finish(step, tools.from_mcp(raw), raw)
            self.assertEqual(step.detail[:200], detail[:200])

    def test_files_solidcraft_wrote(self):
        saved = {"bytes": 29331, "name": "plate", "path": full("plate.sc")}
        self.assertEqual(written_files(answer(saved)), [full("plate.sc")])
        exported = {"bytes": 9669, "format": "Step", "path": full("plate.step")}
        self.assertEqual(written_files(answer({"ok": True, "results": [exported, saved]})),
                         [full("plate.step"), full("plate.sc")])
        self.assertEqual(written_files({"structuredContent": saved}), [full("plate.sc")])

    def test_a_path_alone_is_not_a_file_written(self):
        for value in ({"path": full("opened.step"), "features": 1}, {"path": None, "bytes": 5},
                      {"path": "rel.sc", "bytes": 5}, {"path": full("a.sc"), "bytes": True},
                      {"path": full("a.sc"), "bytes": "9"}, "text", 3):
            self.assertEqual(written_files(answer(value)), [], value)
        self.assertEqual(written_files({"content": [{"type": "text", "text": "/w/plate.sc 29331 bytes"}]}), [])
        self.assertEqual(written_files(None), [])

    def test_the_design_name(self):
        self.assertEqual(design_name(answer({"name": "Bracket", "revision": 3, "timeline": []})), "Bracket")
        self.assertEqual(design_name(answer({"name": "Untitled", "revision": 1})), "")
        saved = {"name": "bracket", "path": full("bracket.sc"), "bytes": 1}
        self.assertEqual(design_name(answer({"results": [{"name": "Plate", "feature": 1}, saved]})), "bracket",
                         "a feature's name is not the design's")


class MessageTest(unittest.TestCase):
    def test_text_and_files(self):
        pdf = b"%PDF-1.7 datasheet"
        prompt, files = message_parts([
            {"type": "text", "text": "  Make this bracket. "},
            {"type": "image", "mimeType": "image/png", "data": PNG_2X2},
            {"type": "image", "mimeType": "image/png", "data": PNG_2X2, "uri": "file:///Users/ada/photo%201.png"},
            {"type": "resource", "resource": {"uri": "file:///d/motor.pdf", "mimeType": "application/pdf",
                                              "blob": base64.b64encode(pdf).decode()}},
            {"type": "resource", "resource": {"uri": "file:///d/notes.txt", "text": "key sk-ant-" + "a" * 30}},
            {"type": "resource_link", "name": "scans", "uri": "file:///d/scans"},
            {"type": "image", "mimeType": "image/png", "data": "not base64!"},
            {"type": "audio", "data": "x"}, "junk"])
        self.assertEqual(prompt, "Make this bracket.\n\n[Attached: scans]")
        self.assertEqual([(f.name, f.kind) for f in files],
                         [("picture-1.png", "attachment"), ("photo 1.png", "attachment"), ("motor.pdf", "attachment"),
                          ("notes.txt", "attachment")])
        self.assertEqual(files[2].data, pdf)
        self.assertNotIn(b"sk-ant", files[3].data)
        self.assertEqual(message_parts(None), ("", []))

    def test_the_title_is_the_first_line(self):
        self.assertEqual(title_of("  Make a   box\nwith holes"), "Make a box")
        self.assertEqual(title_of(""), "")
        self.assertEqual(len(title_of("x" * 500)), 80)


class TranscriptTest(unittest.TestCase):
    def test_a_retried_round_is_kept_once(self):
        t = Transcript()
        t.stream("Build")
        t.stream("\n\n(connection dropped, trying again)\n\nBuilding it.")
        t.said([{"type": "thinking", "thinking": "secret plan"}, {"type": "text", "text": "Building it."}])
        t.stream("Almost d")
        self.assertEqual(t.reply(), "Building it.\n\nAlmost d")

    def test_steps_files_and_pictures(self):
        t = Transcript.of([{"type": "text", "text": "go"}])
        saved = answer({"bytes": 5, "name": "plate", "path": full("plate.sc")})
        t.finish(t.step("save", {}), tools.from_mcp(saved), saved)
        failed = answer({"bytes": 5, "path": full("other.sc")}, isError=True)
        t.finish(t.step("save", {}), tools.from_mcp(failed), failed)
        for _ in range(MAX_PICTURES + 2):
            shot = {"content": [{"type": "image", "mimeType": "image/png", "data": PNG_2X2}]}
            t.finish(t.step("screenshot", {}), tools.from_mcp(shot), shot)
        t.step("batch", {"commands": [{"command": "solid.box"}]})
        self.assertEqual([s.ok for s in t.steps], [True, False] + [True] * (MAX_PICTURES + 2) + [False])
        self.assertEqual(t.steps[-1].detail, "Stopped before it finished.")
        self.assertEqual(t.design, "plate")
        self.assertEqual([(f.name, f.path) for f in t.files()],
                         [*((f"oscar-view-{n}.png", "") for n in range(1, MAX_PICTURES + 1)),
                          ("plate.sc", full("plate.sc"))])
