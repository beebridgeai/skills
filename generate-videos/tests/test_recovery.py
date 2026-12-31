from contextlib import redirect_stderr, redirect_stdout
import io
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch


SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))
import h3
import project


class RecoveryTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name).resolve()
        self.progress = self.folder / "PROGRESS.md"
        self.shot = dict(id="01", prompt="不要输出完整提示词", duration=5)
        h3.write_manifest(self.folder, [self.shot])
        for stub in (patch.dict(os.environ, BEEBRIDGE_API_KEY="unit-test-secret"),
                     patch.object(h3.OPENER, "open", side_effect=AssertionError("禁止联网"))):
            stub.start()
            self.addCleanup(stub.stop)

    def command(self, *args):
        log = io.StringIO()
        with patch.object(sys, "argv", ["h3", args[0], str(self.folder), *args[1:]]), \
                redirect_stdout(log), redirect_stderr(log):
            code = h3.main()
        self.assertNotIn(self.shot["prompt"], log.getvalue())
        return code, log.getvalue()

    def resume(self):
        return subprocess.check_output([sys.executable, str(SCRIPTS / "project.py"), "resume",
                                        str(self.folder)], text=True)

    def test_interrupted_post_and_recovered_receipt(self):
        project.checkpoint(self.folder, request="拍一段五秒短片", confirmed="角色定稿",
                           story="雨天离别", characters="米白开衫", plan="门口中景",
                           todo="复查字幕", next="检查门锁声")
        with patch.object(h3, "api", side_effect=KeyboardInterrupt) as api:
            self.assertEqual(self.command("submit")[0], 130)
            self.assertIn("回执待核实", self.progress.read_text())
            self.assertEqual(self.command("submit")[0], 1)
            self.assertEqual(api.call_count, 1)
        with patch.object(h3, "api", return_value=dict(task=dict(
                id="job42", model=h3.MODEL, status="running"))) as api:
            self.assertEqual(self.command("collect", "--shots", "01", "--task-id", "job42")[0], 2)
            self.assertEqual(self.command("submit")[0], 0)
            api.assert_called_once_with("/v2/query/video_generation/job42")
        project.checkpoint(self.folder, waiting="提交新镜头前确认", error="")
        self.progress.unlink()  # Simulate interruption before the Markdown was published.
        self.assertIn("job42", self.resume() + self.progress.read_text())
        for expected in ("拍一段五秒短片", "角色定稿", "雨天离别", "米白开衫", "门口中景",
                         "复查字幕", "检查门锁声", "提交新镜头前确认", "running", "job42"):
            self.assertIn(expected, self.progress.read_text())
        self.assertNotIn(self.shot["prompt"], self.progress.read_text())

    def test_waiting_blocks_new_posts_and_preserves_legacy_progress(self):
        self.progress.write_text("旧版手工笔记\n")
        project.checkpoint(self.folder, waiting="批准首帧")
        self.assertEqual(self.command("submit")[0], 1)
        self.assertIn("旧版手工笔记", self.progress.read_text())
        with project.job_database(self.folder) as db:
            self.assertFalse(db.execute("SELECT * FROM jobs").fetchall())

    def test_legacy_job_and_poll_changes(self):
        body = h3.request_body(self.shot, self.folder)
        db = sqlite3.connect(self.folder / "jobs.sqlite3")
        db.execute("CREATE TABLE jobs (clip TEXT PRIMARY KEY, fingerprint TEXT NOT NULL,"
                   "nonce TEXT NOT NULL, task_id TEXT)")
        db.execute("INSERT INTO jobs VALUES ('01-v1', ?, 'nonce', 'task42')",
                   (h3.hashlib.sha256(body).hexdigest(),))
        db.commit()
        db.close()
        self.resume()
        self.assertIn("task42", self.progress.read_text())
        states = [dict(id="task42", status=s) for s in ("queued", "running", "running", "succeeded")]
        with patch.object(h3, "api", side_effect=states) as api, patch.object(h3.time, "sleep"), \
                patch.object(h3, "download") as download:
            self.assertEqual(self.command("submit")[0], 0)
            api.assert_not_called()
            code, log = self.command("collect", "--wait", "60")
            self.assertEqual(code, 0)
            self.assertEqual(log.count("running"), 1)
            self.assertEqual(api.call_count, 4)
            download.assert_called_once_with("task42", self.folder / "clips/01-v1.mp4")
            self.assertTrue(all(call.args == ("/v2/query/video_generation/task42",)
                                for call in api.call_args_list))
            self.assertIn("clips/01-v1.mp4", log)

    def test_redaction_and_lost_reply(self):
        payload = "A" * 20000
        with patch.object(h3, "api", side_effect=TimeoutError(
                f"unit-test-secret {payload} data:image/jpeg;base64,{payload} https://private.test")) as api:
            code, log = self.command("submit")
            self.assertEqual(code, 1)
            self.assertLess(len(log), 450)
            for bad in ("unit-test-secret", "base64", "A" * 50, "private.test"):
                self.assertNotIn(bad, log + self.progress.read_text())
            self.assertEqual(self.command("submit")[0], 1)
            self.assertEqual(api.call_count, 1)

    def test_missing_database_cannot_create_a_fresh_claim(self):
        project.checkpoint(self.folder, confirmed="镜 01")
        (self.folder / "jobs.sqlite3").rename(self.folder / "backup.sqlite3")
        self.assertEqual(self.command("submit")[0], 1)
        self.assertFalse((self.folder / "jobs.sqlite3").exists())

    def test_file_prompt_and_parser_errors_never_echo_payloads(self):
        prompt = self.folder / "prompt.txt"
        prompt.write_text(self.shot["prompt"])
        image = self.folder / "frame.jpg"
        image.write_bytes(b"synthetic" * 10000)
        code, out = self.command("generate", "--prompt-file", str(prompt), "--first-frame",
                                 str(image), "--dry-run")
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out)["roles"], ["text", "first_frame"])
        self.assertLess(len(out), 300)
        self.assertNotIn("base64", out)
        invalid = subprocess.run([sys.executable, str(SCRIPTS / "h3.py"), "generate", str(self.folder),
                                  "--prompt-file", str(prompt), "--bad", "A" * 8000],
                                 capture_output=True, text=True)
        self.assertNotEqual(invalid.returncode, 0)
        self.assertNotIn("A" * 50, invalid.stderr)
        self.assertFalse((self.folder / "jobs.sqlite3").exists())

    def test_mocked_join_records_output_and_limits_stderr(self):
        clip = self.folder / "clips/01-v1.mp4"
        clip.parent.mkdir()
        clip.write_bytes(b"test input")
        stream = (dict(width=1920, height=1080), 5, None)
        with patch.object(h3.shutil, "which", return_value="ffmpeg"), \
                patch.object(h3, "probe_clip", return_value=stream), \
                patch.object(h3.subprocess, "run") as execute:
            self.assertEqual(self.command("join")[0], 0)
            self.assertIn("episode.mp4", self.progress.read_text())
            self.assertEqual(execute.call_args.kwargs["stderr"], subprocess.PIPE)
            execute.side_effect = subprocess.CalledProcessError(
                1, ["ffmpeg"], stderr=b"FFmpeg error\n" * 10000)
            code, log = self.command("join")
            self.assertEqual(code, 1)
            self.assertLess(len(log), 400)
            self.assertIn("ffmpeg exit=1", self.progress.read_text())
        self.assertEqual(clip.read_bytes(), b"test input")
