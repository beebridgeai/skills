from contextlib import redirect_stderr
import io
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest


SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))
import h3


class TimelineTest(unittest.TestCase):
    def test_only_warns_on_conflicting_times_in_the_timeline(self):
        for start, expected_warning in [("0:01.5", False), ("0:01", True), ("0:02", True)]:
            with self.subTest(start=start):
                prompt = ("时间轴：\n0:00-0:01.5 - 她抬头。\n"
                          f"{start}-0:05 - 她说 <d>[Chinese] 等一下。</d>\n"
                          "声音：\n0:00-0:05 - 室内底声。")
                warnings = io.StringIO()
                with redirect_stderr(warnings):
                    body = h3.request_body(dict(id="03", duration=5, prompt=prompt), Path("."))
                self.assertEqual(bool(warnings.getvalue()), expected_warning)
                self.assertEqual(json.loads(body)["content"][0]["text"], prompt)

    def test_dry_run_flags_a_timeline_longer_than_the_selected_shot(self):
        with tempfile.TemporaryDirectory() as folder:
            prompt = "时间轴：\n0:00-0:01 - 抬眼。\n0:01-0:09 - 说话。"
            result = subprocess.run(
                [sys.executable, str(SCRIPTS / "h3.py"), "generate", folder,
                 "--prompt", prompt, "--duration", "5", "--dry-run"],
                capture_output=True, text=True, check=True,
            )
            self.assertIn("01-v1", result.stderr)
            self.assertIn("9s", result.stderr)
            self.assertIn("5s", result.stderr)
            self.assertFalse((Path(folder) / "jobs.sqlite3").exists())

    def test_local_audio_adjustment_does_not_change_generation_request(self):
        shot = dict(id="01", prompt="她说完后才转身。")
        original = h3.request_body(shot, Path("."))
        shot["audio_shift_ms"] = -120
        self.assertEqual(h3.request_body(shot, Path(".")), original)
        with tempfile.TemporaryDirectory() as folder:
            run = Path(folder)
            (run / "shots.json").write_text(json.dumps([shot]))
            self.assertEqual(h3.selected_shots(run, "01"), [shot])

    def test_rejects_adjustments_that_would_remove_the_entire_audio_track(self):
        for audio, shift in [(None, 30), (dict(duration="0.5"), -600), (dict(duration="1"), 1000)]:
            with self.subTest(audio=audio, shift=shift), self.assertRaises(ValueError):
                h3.audio_filter(dict(id="01", audio_shift_ms=shift), ({}, 1.0, audio))


@unittest.skipUnless(shutil.which("ffmpeg"), "requires FFmpeg")
class AudioTimingTest(unittest.TestCase):
    def test_source_offsets_and_edit_are_applied_before_padding_the_tail(self):
        # Measure the sample count of a half-second silent track before end padding.
        for video_start, audio_start, shift_ms, expected in [
            (0.5, 0.75, 0, 36000),
            (0.75, 0.5, 0, 12000),
            (0.5, 0.75, -250, 24000),
            (0.5, 0.5, 125, 30000),
        ]:
            with self.subTest(starts=(video_start, audio_start), shift=shift_ms):
                shot = dict(id="01", audio_shift_ms=shift_ms)
                stream = (dict(start_time=video_start), 1.0, dict(start_time=audio_start, duration=0.5))
                filters = h3.audio_filter(shot, stream)
                pcm = subprocess.check_output([
                    "ffmpeg", "-nostdin", "-v", "error", "-f", "lavfi", "-i",
                    "anullsrc=r=48000:cl=stereo:d=0.5", "-af", filters, "-f", "s16le", "-",
                ])
                self.assertEqual(len(pcm) // 4, expected)
