import base64
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "h3.py"
# 256 x 256 grayscale PNG.
PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAQAAAAEAAQAAAAB0CZXLAAAAH0lEQVR42u3BAQ0A"
    "AADCoPdPbQ43oAAAAAAAAAAAvg0hAAABYOSdlwAAAABJRU5ErkJggg=="
)


class StoryboardImportTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.run_dir = Path(tmp.name) / "episode"
        self.frames = self.run_dir / "storyboards"
        self.frames.mkdir(parents=True)
        (self.frames / "01.PNG").write_bytes(PNG)
        self.source = Path(tmp.name) / "shots.md"
        self.source.write_text(
            "## 01｜中景\n```text\n两人在桌边坐下。\n```\n"
            "## 02｜反拍\n```text\n苏晚抬眼。\n```\n"
            "## 03｜接动作\n接帧自 02\n```text\n她伸出手。\n```\n",
            encoding="utf-8",
        )
        self.manifest = self.run_dir / "shots.json"

    def prepare(self, *options):
        return subprocess.run(
            [sys.executable, str(SCRIPT), "prepare", str(self.source), str(self.run_dir), *options],
            capture_output=True, text=True,
        )

    def test_binds_frames_by_shot_number_except_for_continuations(self):
        for name in ("02.png", "03.png"):
            (self.frames / name).write_bytes(PNG)
        result = self.prepare("--use-storyboards")
        self.assertEqual(result.returncode, 0, result.stderr)
        one, two, three = json.loads(self.manifest.read_text(encoding="utf-8"))
        self.assertEqual(one["first_frame"], "storyboards/01.PNG")
        self.assertEqual(two["first_frame"], "storyboards/02.png")
        self.assertEqual(three["continue_from"], "02")
        self.assertNotIn("first_frame", three)

    def test_missing_or_ambiguous_frame_reports_shot_before_writing_manifest(self):
        for files in ((), ("02.png", "02.webp")):
            with self.subTest(files=files):
                for name in files:
                    (self.frames / name).touch()
                result = self.prepare("--use-storyboards")
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("镜头 02", result.stderr)
                self.assertFalse(self.manifest.exists())

    def test_empty_frame_reports_the_shot(self):
        (self.frames / "02.png").touch()
        result = self.prepare("--use-storyboards")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("镜头 02", result.stderr)
        self.assertFalse(self.manifest.exists())

    def test_plain_prepare_keeps_text_only_shots(self):
        result = self.prepare()
        self.assertEqual(result.returncode, 0, result.stderr)
        shots = json.loads(self.manifest.read_text(encoding="utf-8"))
        self.assertTrue(all("first_frame" not in shot for shot in shots))
