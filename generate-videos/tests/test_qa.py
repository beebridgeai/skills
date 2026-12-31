import base64
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

try:
    from PIL import Image
except ImportError:
    Image = None

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))
import h3


@unittest.skipUnless(Image, "Pillow required for local previews")
class PreviewTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.run_dir = Path(tmp.name).resolve()
        self.folder = self.run_dir / "storyboards"
        self.folder.mkdir()
        self.source = self.folder / "01.png"
        Image.new("RGB", (1920, 1080), "red").save(self.source)

    def qa(self, cmd, *args, ok=True):
        result = subprocess.run([sys.executable, str(SCRIPTS / "qa.py"), cmd, str(self.run_dir),
                                 *map(str, args)], capture_output=True, text=True)
        self.assertEqual(result.returncode == 0, ok, result.stderr)
        self.assertLess(len(result.stdout), 5000)
        self.assertNotIn("base64", result.stdout + result.stderr)
        return json.loads(result.stdout) if ok else result.stderr

    def dimensions(self, file):
        with Image.open(self.run_dir / file) as image:
            return image.size

    def test_batch_cache_and_one_changed_asset(self):
        for i in range(2, 21):
            size = (1080, 1920) if 7 <= i <= 12 else (1920, 1080)
            Image.new("RGB", size, (14 * (i % 16), 60, 50)).save(self.folder / f"{i:02d}.png")
        files = sorted(self.folder.glob("*.png"))
        original = [hashlib.sha256(f.read_bytes()).hexdigest() for f in files]
        first = self.qa("scan")
        self.assertEqual((first["generated"], first["pending"]), (20, 4))
        self.assertEqual(first["estimated_bytes"], 0)
        sheets = [self.run_dir / p for p in first["review"]]
        previews = sorted((self.run_dir / "_work/previews").glob("*.jpg"))
        self.assertEqual(len(previews), 20)
        for preview in previews:
            self.assertIn(self.dimensions(preview), ((512, 288), (288, 512)))
            self.assertLessEqual(preview.stat().st_size, 160000)
        self.assertTrue(all(1280 <= max(self.dimensions(s)) <= 1600 for s in sheets))
        self.assertNotEqual(self.dimensions(sheets[0]), self.dimensions(sheets[1]))
        rows = [json.loads(s.with_suffix(".json").read_text()) for s in sheets]
        self.assertEqual([len(row) for row in rows], [6, 6, 6, 2])
        self.assertEqual([x["label"] for row in rows for x in row], [p.stem for p in files])
        mtimes = {f: f.stat().st_mtime_ns for f in previews + sheets}
        self.assertEqual(self.qa("scan")["reused"], 20)
        self.assertTrue(all(f.stat().st_mtime_ns == m for f, m in mtimes.items()))
        self.qa("mark", *sheets, "--result", "测试通过")
        self.assertEqual(self.qa("scan")["pending"], 0)
        self.assertEqual(original, [hashlib.sha256(f.read_bytes()).hexdigest() for f in files])
        Image.new("RGB", (1080, 1920), "blue").save(files[7])
        self.qa("mark", sheets[1], "--result", "过期", ok=False)
        next_scan = self.qa("scan")
        self.assertEqual((next_scan["generated"], next_scan["checked_skipped"]), (1, 19))
        self.assertEqual(self.qa("view", next_scan["review"][0])["sources"], ["storyboards/08.png"])
        self.qa("mark", files[7], "--result", "重做", "--issues", "衣服不对", "--regenerate")
        row = self.qa("status", files[7])["records"][0]["data"]
        self.assertTrue(row["checked"] and row["regenerate"])
        self.assertEqual(row["issues"], "衣服不对")

    def test_crop_and_generation_payload_keep_original(self):
        raw = self.source.read_bytes()
        preview = self.qa("scan")["review"][0]
        detail = self.qa("scan", self.source, "--detail")["review"][0]
        crop = self.qa("scan", self.source, "--crop", 123, 200, 480, 240)["review"][0]
        self.assertEqual(self.dimensions(detail), (768, 432))
        self.assertEqual(self.dimensions(crop), (480, 240))
        self.assertEqual(self.source.read_bytes(), raw)
        self.assertEqual(base64.b64decode(h3.image_url(str(self.source), self.run_dir).split(",")[1]), raw)
        for path in (preview, detail, crop):
            with self.assertRaises(ValueError):
                h3.image_url(path, self.run_dir)
        self.qa("scan", self.source, "--crop", 0, 1000, 123, 123, ok=False)

    def test_budget_counts_reservations_duplicates_and_auto_returns(self):
        preview = self.qa("scan")["review"][0]
        amount = len(base64.b64encode((self.run_dir / preview).read_bytes()))
        self.assertTrue(self.qa("view", preview)["allow"])
        blocked = self.qa("view", preview)
        self.assertFalse(blocked["allow"])
        self.assertEqual(blocked["estimated_bytes"], amount)
        self.assertEqual(self.qa("view", preview, "--reason", "复核文字")["estimated_bytes"], 2*amount)
        cfg = dict(compress_mb=2*amount/1e6, text_mb=3*amount/1e6, handoff_mb=5*amount/1e6)
        (self.run_dir / "_work/qa.json").write_text(json.dumps(cfg))
        smaller = self.qa("scan")["review"][0]
        self.assertEqual(max(self.dimensions(smaller)), 384)
        seen = self.qa("view", preview, "--seen")
        self.assertEqual(seen["mode"], "text")
        self.assertFalse(seen["allow"])
        self.assertFalse(self.qa("view", smaller)["allow"])
        auto = self.qa("view", self.source, "--seen")
        self.assertEqual(auto["mode"], "handoff")
        self.assertFalse(self.qa("view", smaller, "--reason", "复核")["allow"])
        self.assertIn("切换新会话", (self.run_dir / "PROGRESS.md").read_text())
        fresh = json.loads(subprocess.check_output([sys.executable, str(SCRIPTS / "project.py"),
                                                    "resume", str(self.run_dir), "--new-session"]))
        self.assertEqual(fresh["estimated_bytes"], 0)
        self.assertEqual(fresh["lifetime_bytes"], auto["estimated_bytes"])

    def test_no_original_or_video_by_default(self):
        self.qa("view", self.source, ok=False)
        video = self.run_dir / "clip.mp4"
        video.write_bytes(b"fake")
        self.qa("view", video, "--seen", ok=False)
        result = self.qa("view", self.source, "--seen")
        self.assertFalse(result["allow"])
        self.assertEqual(result["estimated_bytes"], len(base64.b64encode(self.source.read_bytes())))

    def test_corrupt_replacement_invalidates_review_and_stale_preview(self):
        old = self.qa("scan")["review"][0]
        self.qa("mark", old, "--result", "原始版本")
        self.source.write_bytes(b"not an image")
        self.qa("view", old, ok=False)
        self.qa("scan", ok=False)
        self.assertFalse(self.qa("status", self.source)["records"][0]["data"]["checked"])
        self.qa("mark", self.source, "--result", "不可登记", ok=False)

    def test_per_view_limit_applies_after_settings_change(self):
        old = self.qa("scan")["review"][0]
        (self.run_dir / "_work/qa.json").write_text('{"single_mb":0.001}')
        denied = self.qa("view", old)
        self.assertFalse(denied["allow"])
        self.assertEqual(denied["estimated_bytes"], 0)
        smaller = self.qa("scan")["review"][0]
        self.assertLessEqual(self.qa("view", smaller)["image_bytes"], 1000)
