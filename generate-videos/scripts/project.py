#!/usr/bin/env python3
"""记录创作决策，或用同一项目目录离线恢复进度。"""
import argparse
from contextlib import closing, contextmanager
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import sqlite3
import sys
import tempfile

FIELDS = {"request": "用户原始需求", "confirmed": "已确认", "waiting": "等待确认",
          "story": "主题及剧情", "characters": "人物与一致性要求", "plan": "分镜规划",
          "done": "已完成", "issues": "当前问题", "todo": "未完成", "next": "下一步"}
MARKER = "<!-- generate-videos:progress -->"
END_MARKER = "<!-- /generate-videos:progress -->"
DEFAULTS = dict(normal=512, detail=768, quality=76, target_kb=160, sheet=1440,
                single_mb=1, compress_mb=30, text_mb=50, handoff_mb=70)
MB = 1_000_000


@contextmanager
def output_file(path, *, exclusive=False):
    """Publish a complete file in one step, even with competing readers."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, suffix=path.suffix, delete=False) as f:
        temp = Path(f.name)
    try:
        yield temp
        if exclusive:
            os.link(temp, path)
        else:
            os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


def redact(message):
    text = str(message)
    key = os.environ.get("BEEBRIDGE_API_KEY", "").strip()
    if key:
        text = text.replace(key, "[key]")
    return re.sub(r"https?://\S+|data:\S+|Bearer\s+\S+|\bsk-[\w-]+|[A-Za-z0-9+/=_-]{160,}"
                  r"|(?:api[_-]?key|authorization|access_token)\s*['\"]?\s*[:=]\s*['\"]?[^\s,]+",
                  "[redacted]", text, flags=re.I)


def safe_message(message):
    return " ".join(redact(message).split())[:300]


class Parser(argparse.ArgumentParser):
    def error(self, message):
        super().error(safe_message(message))


def emit(**fields):
    print(json.dumps(fields, ensure_ascii=False, separators=(",", ":")), flush=True)


def relative(run, path):
    try:
        return path.resolve().relative_to(run).as_posix()
    except ValueError:
        return str(path.resolve())


@contextmanager
def job_database(run):
    run.mkdir(parents=True, exist_ok=True)
    path = run / "jobs.sqlite3"
    progress = run / "PROGRESS.md"
    if (not path.exists() or not path.stat().st_size) and progress.exists():
        if MARKER in progress.read_text(encoding="utf-8-sig"):
            raise ValueError("项目缺少原 jobs.sqlite3，请先恢复数据库并核对蜂桥任务，禁止重提")
    with closing(sqlite3.connect(path, timeout=30)) as db:
        # Preserve the original claim table and outstanding receipts from older runs.
        db.executescript("""
            CREATE TABLE IF NOT EXISTS jobs (clip TEXT PRIMARY KEY, fingerprint TEXT NOT NULL,
                                            nonce TEXT NOT NULL, task_id TEXT);
            CREATE TABLE IF NOT EXISTS job_state (clip TEXT PRIMARY KEY, status TEXT, detail TEXT);
            CREATE TABLE IF NOT EXISTS project (key TEXT PRIMARY KEY, value TEXT);
            CREATE TABLE IF NOT EXISTS assets (path TEXT PRIMARY KEY, data TEXT);
            CREATE TABLE IF NOT EXISTS views (session INTEGER, digest TEXT, bytes INTEGER, count INTEGER,
                                              PRIMARY KEY(session, digest));
        """)
        yield db


def put(db, key, value):
    db.execute("INSERT OR REPLACE INTO project VALUES (?, ?)", (key, str(value)))


def get(db, key, default=""):
    row = db.execute("SELECT value FROM project WHERE key=?", (key,)).fetchone()
    return row[0] if row else default


def settings(run):
    path = run / "_work" / "qa.json"
    cfg = DEFAULTS.copy()
    if path.is_file():
        custom = json.loads(path.read_text(encoding="utf-8-sig"))
        if not isinstance(custom, dict) or custom.keys() - cfg.keys():
            raise ValueError("请核对 _work/qa.json 的字段")
        cfg.update(custom)
    if not (all(type(v) in (int, float) and 0 < v < float("inf") for v in cfg.values())
            and all(type(cfg[k]) is int for k in ("normal", "detail", "quality", "target_kb", "sheet"))
            and cfg["normal"] <= cfg["detail"] <= 5760 and 1 <= cfg["quality"] <= 95
            and 320 <= cfg["sheet"] <= 4096 and cfg["compress_mb"] < cfg["text_mb"] < cfg["handoff_mb"]):
        raise ValueError("请核对 _work/qa.json 的尺寸、质量和递增预算")
    return cfg


def budget(db, cfg):
    session = int(get(db, "session", "1"))
    used, total = db.execute("SELECT sum(CASE WHEN session=? THEN bytes*count ELSE 0 END), "
                             "sum(bytes*count) FROM views", (session,)).fetchone()
    used = (used or 0) + int(get(db, "carry", "0"))
    mode = "normal"
    for level in ("compress", "text", "handoff"):
        if used >= cfg[level + "_mb"] * MB:
            mode = level
    return dict(session=session, estimated_bytes=used, lifetime_bytes=total or 0, mode=mode)


def task_state(db, run, clip, status, detail=""):
    state = (safe_message(status), safe_message(detail))
    if db.execute("SELECT status,detail FROM job_state WHERE clip=?", (clip,)).fetchone() == state:
        return False
    with db:
        db.execute("INSERT OR REPLACE INTO job_state VALUES (?,?,?)", (clip, *state))
    snapshot(db, run)
    return True


def shot_line(shot):
    name = f"{int(shot['id']):02d}-v{shot.get('take', 1)}"
    duration = f"{shot['duration']}s" if "duration" in shot else "默认 15s"
    ratio = shot.get("ratio", "默认 9:16")
    inputs = []
    for role in ("first_frame", "last_frame", "continue_from"):
        if role in shot:
            inputs.append(f"{role}={safe_message(shot[role])}")
            ratio = "跟随帧"
    for ref in shot.get("reference_images", []):
        inputs.append("参考=" + safe_message(ref))
    title = safe_message(shot.get("title", ""))[:60]
    return f"{name} {title} {duration} {ratio} {' '.join(inputs)}".rstrip()


def project_rows(db, run):
    tasks, actions, plan, assets = [], [], [], []
    for clip, task_id, status, detail in db.execute(
            "SELECT j.clip,j.task_id,s.status,s.detail FROM jobs j "
            "LEFT JOIN job_state s USING(clip) ORDER BY j.rowid"):
        status = status or ("待续查" if task_id else "回执待核实")
        local = f"clips/{clip}.mp4"
        if status == "downloaded" and not (run / local).is_file():
            status = "原片缺失"
        if not task_id:
            actions.append(f"{clip} 先核实创建回执，禁止重提")
        elif status not in ("downloaded", "failed", "cancelled", "canceled"):
            actions.append(f"{clip} 用 collect 续查 {task_id}")
        elif status != "downloaded":
            actions.append(f"{clip} 核对失败原因和重做授权")
        tasks.append(f"{clip} · {task_id or '无 ID'} · {status} "
                     f"{local if status == 'downloaded' else ''} {detail or ''}".rstrip())
    manifest = run / "shots.json"
    if manifest.is_file():
        try:
            plan = [shot_line(s) for s in json.loads(manifest.read_text(encoding="utf-8-sig"))]
        except (ValueError, TypeError, KeyError):
            plan = ["请检查 shots.json 格式，保留原文件"]
    for source, data in db.execute("SELECT path,data FROM assets ORDER BY path"):
        asset = json.loads(data)
        result = asset["result"] if asset["checked"] else "未检查"
        assets.append(f"{source} · {result} {asset['issues']} "
                      f"{'需重做' if asset['regenerate'] else ''}".rstrip())
    return tasks, actions, plan, assets


def snapshot(db, run):
    """Render committed facts. Recovery can repeat this after an abrupt exit."""
    path = run / "PROGRESS.md"
    with db:
        db.execute("BEGIN IMMEDIATE")
        notes = dict(db.execute("SELECT key,value FROM project"))
        try:
            usage = budget(db, settings(run))
        except ValueError:
            usage = budget(db, DEFAULTS)
            notes["error"] = "请检查 _work/qa.json，进度按默认值估算"
        updated = datetime.now(timezone.utc).isoformat(timespec="seconds")
        tasks, actions, plan, assets = project_rows(db, run)
        if notes.get("waiting"):
            actions.insert(0, "等待用户确认 " + notes["waiting"])
        if usage["mode"] == "handoff":
            actions.insert(0, "图片估算已达交接阈值，请切换新会话继续")
        if notes.get("error"):
            actions.insert(0, "核对最近异常 " + notes["error"])
        if not actions:
            actions.append(notes.get("next") or "核对分镜、素材和用户授权，再继续未完成步骤")
        notes.setdefault("next", actions[0])
        lines = [MARKER, "# 视频项目进度", "", f"更新时间 {updated}",
                 f"图片估算 {usage['estimated_bytes']} B · {usage['mode']} · 非 HTTP 实测",
                 "", "## 恢复时先处理", *["- " + x for x in actions], ""]
        for key, label in FIELDS.items():
            lines.extend([f"## {label}", notes.get(key) or "未记录", ""])
        for title, rows in (("分镜清单 · shots.json", plan), ("视频任务 · jobs.sqlite3", tasks),
                            ("素材与审阅", assets)):
            lines.extend(["## " + title, *["- " + row for row in rows or ["暂无"]], ""])
        lines.extend(["## 剪辑输出", notes.get("output", "未记录"), "", END_MARKER, ""])
        previous = path.read_text(encoding="utf-8-sig") if path.is_file() else ""
        manual, _, old = previous.partition(MARKER)
        trailing = old.partition(END_MARKER)[2].lstrip("\n")
        with output_file(path) as temp:
            temp.write_text((manual.rstrip() + "\n\n" if manual else "") + "\n".join(lines) + trailing,
                            encoding="utf-8")
    return dict(progress=str(path), tasks=len(tasks), assets=len(assets),
                first=safe_message(actions[0]), waiting=safe_message(notes.get("waiting", "")), **usage)


def checkpoint(run, **updates):
    with job_database(run) as db:
        with db:
            db.execute("BEGIN IMMEDIATE")
            for key, value in updates.items():
                if value is None:
                    continue
                value = redact(value).strip()
                if key in ("done", "confirmed"):
                    previous = get(db, key)
                    if value in previous.splitlines():
                        continue
                    value = (previous + "\n" + value).strip()
                put(db, key, value)
        return snapshot(db, run)


def failure(run, message):
    if run.is_dir():
        try:
            checkpoint(run, error=safe_message(message))
        except (OSError, ValueError, sqlite3.Error) as error:
            print("进度保存失败 " + safe_message(error), file=sys.stderr)


def main():
    parser = Parser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    note = commands.add_parser("note", help="创建项目或更新指定字段，已确认和已完成按行追加")
    resume = commands.add_parser("resume", help="离线刷新进度，不发起请求")
    for cmd in (note, resume):
        cmd.add_argument("run", type=Path)
    for field, label in FIELDS.items():
        note.add_argument("--" + field, help=label)
    note.add_argument("--request-file", type=Path, help="从 UTF-8 文件读取原始需求")
    note.add_argument("--clear-error", action="store_true", help="已处理最近异常")
    resume.add_argument("--new-session", action="store_true", help="仅在确实切换会话后开始新一轮估算")
    resume.add_argument("--carry-bytes", type=int, default=0, help="同会话其他项目已用图片估算")
    args = parser.parse_args()
    run = args.run.resolve()
    if args.command == "note":
        updates = {k: getattr(args, k) for k in FIELDS}
        if args.request_file:
            updates["request"] = args.request_file.read_text(encoding="utf-8-sig")
        if args.clear_error:
            updates["error"] = ""
        for folder in ("characters", "storyboards", "prompts", "clips", "output",
                       "_work/previews", "_work/qa", "_work/logs"):
            (run / folder).mkdir(exist_ok=True, parents=True)
        emit(**checkpoint(run, **updates))
    else:
        if not run.is_dir() or not any((run / f).exists() for f in
                                        ("jobs.sqlite3", "shots.json", "PROGRESS.md", "storyboards", "clips")):
            raise ValueError("找不到原项目，请核对目录，勿新建或重提")
        if args.carry_bytes < 0:
            raise ValueError("--carry-bytes 不能为负")
        with job_database(run) as db:
            with db:
                if args.new_session:
                    put(db, "session", int(get(db, "session", "1")) + 1)
                    put(db, "carry", args.carry_bytes)
                elif args.carry_bytes:
                    put(db, "carry", args.carry_bytes)
            emit(**snapshot(db, run))


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, sqlite3.Error) as exc:
        sys.exit(safe_message(exc))
