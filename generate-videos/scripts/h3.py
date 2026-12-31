#!/usr/bin/env python3
"""使用蜂桥 AI 的 MiniMax-H3 生成视频、续查任务、下载原片或拼接分镜。"""
import base64
import hashlib
import http.client
import json
import math
import os
from pathlib import Path
import re
import shutil
import sqlite3
import struct
import subprocess
import sys
import tempfile
import time
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import build_opener, HTTPRedirectHandler, Request
import uuid

from project import (Parser, checkpoint, emit, failure, get, job_database, output_file,
                     relative, safe_message, snapshot, task_state)

API = "https://api.beeaicloud.com"
MODEL = "MiniMax-H3"
RATIOS = ("9:16", "16:9", "1:1", "4:3", "3:4", "21:9", "adaptive")
SIZES = ("768P", "2K")
IMAGE_TYPES = {".png": "png", ".jpg": "jpeg", ".jpeg": "jpeg", ".webp": "webp",
               ".heic": "heic", ".heif": "heif"}
ID = re.compile(r"[A-Za-z0-9_-]{1,128}")
FIELDS = {"id", "title", "prompt", "take", "duration", "ratio", "resolution",
          "generate_audio", "first_frame", "last_frame", "reference_images", "continue_from",
          "audio_shift_ms"}


def require(condition, message):
    if not condition:
        raise ValueError(message)


def read_prompts(source):
    text = source.read_text(encoding="utf-8-sig")
    if source.suffix.lower() != ".md":
        require(text.strip(), "提示词为空")
        return [("01", source.stem, text.rstrip("\n"), None)]
    headings = list(re.finditer(r"^##[ \t]+(\d+)[ \t]*[｜|][ \t]*(.+)$", text, re.M))
    require(headings, "分镜 Markdown 使用「## 01｜标题」和一个 text 代码块；单段提示词可直接保存成 .txt")
    parts = []
    for index, match in enumerate(headings):
        end = headings[index + 1].start() if index + 1 < len(headings) else len(text)
        section = text[match.end():end].strip()
        lines = section.splitlines()
        parent = None
        if lines and lines[0].startswith("接帧自"):
            link = re.fullmatch(r"接帧自[ \t]+([0-9]+)", lines[0].strip())
            require(link, f"镜头 {match[1]} 的接帧行请写成「接帧自 04」")
            parent = f"{int(link[1]):02d}"
            lines = "\n".join(lines[1:]).lstrip().splitlines()
        require(len(lines) >= 3 and lines[0].rstrip() in ("~~~text", "~~~", "```text", "```")
                and lines[-1].strip() == lines[0][:3]
                and not any(line.strip().startswith(lines[0][:3]) for line in lines[1:-1]),
                f"镜头 {match[1]} 需要一个完整的提示词代码块")
        prompt = "\n".join(lines[1:-1])
        require(prompt.strip(), f"镜头 {match[1]} 提示词为空")
        parts.append((f"{int(match[1]):02d}", match[2].strip(), prompt, parent))
    return parts


def make_shot(number, title, prompt, args):
    return dict(id=number, title=title, prompt=prompt, take=1, duration=args.duration,
                ratio=args.ratio, resolution=args.resolution, generate_audio=not args.silent)


def write_manifest(run, shots):
    with output_file(run / "shots.json", exclusive=True) as temp:
        temp.write_text(json.dumps(shots, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def prepare(args):
    shots = {}
    for number, title, prompt, parent in read_prompts(args.source):
        require(int(number) > 0 and number not in shots, "镜号须是唯一的正整数")
        shot = make_shot(number, title, prompt, args)
        if parent is not None:
            require(parent in shots, f"{number} 的接帧来源 {parent} 须出现在本镜之前")
            shot["continue_from"] = parent
        elif args.use_storyboards:
            frames = [path for path in (args.run / "storyboards").glob(f"{number}.*")
                      if path.stem == number and path.suffix.lower() in IMAGE_TYPES and path.is_file()]
            require(len(frames) == 1,
                    f"镜头 {number} 需要一张按镜号命名的分镜图（如 storyboards/{number}.png），找到 {len(frames)} 张")
            frame = frames[0]
            require(frame.stat().st_size > 0, f"镜头 {number} 的分镜图为空：{frame.name}")
            shot["first_frame"] = frame.relative_to(args.run).as_posix()
        shots[number] = shot
    write_manifest(args.run, list(shots.values()))
    checkpoint(args.run, done=f"已导入 {len(shots)} 个分镜 · shots.json")
    emit(shots=len(shots), manifest=str(args.run / "shots.json"))


def selected_shots(run, selector):
    shots = json.loads((run / "shots.json").read_text(encoding="utf-8-sig"))
    require(isinstance(shots, list) and shots, "shots.json 需要一个非空镜头数组")
    known = {}
    for shot in shots:
        require(isinstance(shot, dict) and not shot.keys() - FIELDS, "镜头包含未知字段")
        raw_id = str(shot.get("id", ""))
        require(re.fullmatch(r"[0-9]+", raw_id) and int(raw_id) > 0, "镜号须是正整数")
        number = int(raw_id)
        require(number not in known, f"镜号重复 {number}")
        shot["id"] = f"{number:02d}"
        take = shot.get("take", 1)
        require(type(take) is int and take > 0, f"镜头 {number} 的 take 须是正整数")
        if "continue_from" in shot:
            parent = str(shot["continue_from"])
            require(re.fullmatch(r"[0-9]+", parent) and int(parent) in known,
                    f"{clip_name(shot)} 的 continue_from 须填清单中排在本镜之前的镜号")
            require("first_frame" not in shot and not shot.get("reference_images"),
                    f"{clip_name(shot)} 将从 {parent} 取首帧，请移除 first_frame 和 reference_images")
            shot["continue_from"] = clip_name(known[int(parent)])
        known[number] = shot
    if selector is None:
        return list(known.values())
    wanted = set()
    for part in selector.split(","):
        match = re.fullmatch(r"(\d+)(?:-(\d+))?", part.strip())
        require(match, f"镜号选择格式错误 {part}")
        start, end = int(match[1]), int(match[2] or match[1])
        require(0 <= end - start < len(known), f"镜号区间超出清单 {part}")
        numbers = range(start, end + 1)
        require(all(n in known for n in numbers), f"清单缺少所选镜号 {part}")
        wanted.update(numbers)
    return [shot for n, shot in known.items() if n in wanted]


def clip_name(shot):
    return f"{shot['id']}-v{shot.get('take', 1)}"


def https_url(value):
    url = urlsplit(value)
    return url.scheme == "https" and url.hostname and url.username is None and url.password is None


def image_url(value, run):
    require(isinstance(value, str) and value.strip(), "图片须是本地路径或 HTTPS URL")
    if "://" in value:
        require(https_url(value), "远程图片需要 HTTPS URL")
        return value
    path = run / Path(value).expanduser()
    require(not any((run / "_work" / folder).resolve() in path.resolve().parents
                    for folder in ("previews", "qa")), "请使用高清原图，不能将审阅图传给 H3")
    kind = IMAGE_TYPES.get(path.suffix.lower())
    require(kind and path.is_file(), f"请检查本地图片及扩展名 {path.name}")
    require(0 < path.stat().st_size <= 30 * 1024**2, f"图片为空或超过 30 MiB {path.name}")
    data = base64.b64encode(path.read_bytes()).decode("ascii")
    return f"data:image/{kind};base64,{data}"


def last_frame_url(clip):
    require(shutil.which("ffmpeg"), "从上游原片取末帧需要 FFmpeg")
    with tempfile.TemporaryDirectory() as folder:
        frame = Path(folder) / "last.png"
        # Seek near the end when possible; an unusually long audio tail can contain no video frames.
        for seek in (["-sseof", "-1"], []):
            subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-xerror", *seek, "-i", str(clip),
                            "-map", "0:v:0", "-vsync", "0", "-update", "1", str(frame)], check=True, stderr=subprocess.PIPE)
            if frame.is_file() and frame.stat().st_size:
                break
        return image_url(frame.name, frame.parent)


def check_timeline(shot, duration):
    # Only check the skill's structured timeline. Keep free-form prompts and dialogue intact.
    section = re.search(r"^时间轴[：:][ \t]*\n(.*?)(?=^(?:摄影机|声音|风格|硬性约束)[：:]|\Z)",
                        shot["prompt"], re.M | re.S)
    if not section:
        return
    stamp = r"(\d{1,2}):([0-5]\d(?:\.\d+)?)"
    beats = re.findall(rf"^[ \t]*{stamp}[ \t]*[-–—][ \t]*{stamp}", section[1], re.M)
    end = 0.0
    for minute, second, end_minute, end_second in beats:
        start = int(minute) * 60 + float(second)
        next_end = int(end_minute) * 60 + float(end_second)
        if start != end or next_end <= start:
            print(f"{clip_name(shot)}  请核对时间轴，{end:g}s 后的时段为 {start:g}–{next_end:g}s",
                  file=sys.stderr)
            return
        end = next_end
    if beats and end != duration:
        print(f"{clip_name(shot)}  时间轴结束于 {end:g}s，申请时长为 {duration}s，请核对", file=sys.stderr)


def request_body(shot, run, *, inherited_frame=None, awaiting_frame=False):
    text = shot.get("prompt")
    require(isinstance(text, str) and text.strip(), "缺少提示词")
    require(len(text) <= 7000, "单镜头提示词最多 7000 个字符")
    duration, ratio = shot.get("duration", 15), shot.get("ratio", "9:16")
    size, sound = shot.get("resolution", "768P"), shot.get("generate_audio", True)
    require(type(duration) is int and 4 <= duration <= 15, "时长须为 4–15 的整数秒")
    check_timeline(shot, duration)
    require(size in SIZES, "本 skill 提供 768P 和 2K 两档分辨率")
    require(ratio in RATIOS and type(sound) is bool, "请检查画幅和声音选项")
    refs = shot.get("reference_images", [])
    frames = [(role, shot[role]) for role in ("first_frame", "last_frame") if role in shot]
    require(isinstance(refs, list) and len(refs) <= 9, "reference_images 须是最多 9 张图的数组")
    follows_clip = inherited_frame is not None or awaiting_frame
    require(not (follows_clip and "first_frame" in shot), "接帧镜头的首帧已由上游提供")
    require(not ((frames or follows_clip) and refs), "首尾帧和角色参考图必须分开使用")
    require(frames or refs or follows_clip or ratio != "adaptive", "纯文本生成需指定具体画幅")
    content = [{"type": "text", "text": text}]
    media_bytes = 0
    if inherited_frame is not None:
        content.append({"type": "image_url", "role": "first_frame", "image_url": {"url": inherited_frame}})
        media_bytes = len(inherited_frame)
    for role, image in frames + [("reference_image", item) for item in refs]:
        url = image_url(image, run)
        media_bytes += len(url)
        require(media_bytes <= 64 * 1024**2, "图片使请求超过 64 MiB，可改用 HTTPS 图片链接")
        content.append({"type": "image_url", "role": role, "image_url": {"url": url}})
    payload = dict(model=MODEL, content=content, duration=duration, resolution=size,
                   ratio="adaptive" if frames or follows_clip else ratio, generate_audio=sound)
    body = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    require(len(body) <= 64 * 1024**2, "请求体超过 64 MiB，可改用 HTTPS 图片链接")
    return body


class Redirects(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        is_content = urlsplit(req.full_url).path.endswith("/content")
        require(req.get_method() == "GET" and https_url(newurl)
                and (is_content or not req.has_header("Authorization")), "意外的 API 重定向")
        redirected = super().redirect_request(req, fp, code, msg, headers, newurl)
        if redirected is not None:
            redirected.remove_header("Authorization")
        return redirected


OPENER = build_opener(Redirects())


def api_key():
    key = os.environ.get("BEEBRIDGE_API_KEY", "").strip()
    require(key, "在线调用需要在运行环境设置 BEEBRIDGE_API_KEY")
    return key


def gateway_request(path, accept, body=None):
    req = Request(API + path, data=body, headers={"Accept": accept})
    req.add_unredirected_header("Authorization", "Bearer " + api_key())
    return req


def api(path, body=None):
    req = gateway_request(path, "application/json", body)
    if body is not None:
        req.add_header("Content-Type", "application/json")
    with OPENER.open(req, timeout=60) as response:
        data = json.load(response)
    require(isinstance(data, dict), "蜂桥返回了非对象响应")
    if data.get("error"):
        error = data["error"]
        if isinstance(error, dict):
            error = error.get("message") or error.get("code") or "API error"
        raise ValueError(safe_message(f"{error} {data.get('request_id', '')}".strip()))
    return data


def explain(exc):
    if isinstance(exc, subprocess.CalledProcessError):
        detail = (exc.stderr or b"").decode("utf-8", "replace")
        return safe_message(f"{exc.cmd[0]} exit={exc.returncode} {detail}")
    if isinstance(exc, HTTPError):
        try:
            data = json.loads(exc.read(8192))
            detail = data.get("error", {}).get("message", "") if isinstance(data, dict) else ""
            trace = data.get("request_id", "") if isinstance(data, dict) else ""
        except (ValueError, AttributeError, OSError, http.client.HTTPException):
            detail = trace = ""
        finally:
            exc.close()
        trace = trace or exc.headers.get("X-Request-ID", "")
        return safe_message(f"HTTP {exc.code} {detail} {trace}".strip())
    return safe_message(exc)


def record_task(db, clip, nonce, task_id):
    with db:
        changed = db.execute("UPDATE jobs SET task_id=? WHERE clip=? AND nonce=? "
                             "AND (task_id IS NULL OR task_id=?)", (task_id, clip, nonce, task_id)).rowcount
    require(changed == 1, f"{clip} 的提交记录已变化，请核对任务 ID")


def submit(db, run, shot, body):
    name = clip_name(shot)
    fingerprint = hashlib.sha256(body).hexdigest()
    # Claim this take locally before a billable POST, including across processes.
    with db:
        db.execute("BEGIN IMMEDIATE")
        fresh = db.execute("INSERT OR IGNORE INTO jobs (clip, fingerprint, nonce) VALUES (?, ?, ?)",
                           (name, fingerprint, uuid.uuid4().hex)).rowcount == 1
        if fresh:
            require(not get(db, "waiting"), "尚有待确认事项，请先查看 PROGRESS.md")
            require(not (run / "clips" / (name + ".mp4")).exists(),
                    f"{name} 已有原片但缺少记录，请核实原任务，禁止重提")
            api_key()
    row = db.execute(
        "SELECT fingerprint, nonce, task_id FROM jobs WHERE clip=?", (name,)).fetchone()
    require(row, f"{name} 的提交记录已变化，请核实原任务")
    saved, nonce, task_id = row
    require(saved == fingerprint, f"{name} 请求已变化，请先核实原任务。仅在获准重做后更改 take")
    if task_id:
        emit(clip=name, task_id=task_id, status="existing", next="collect")
        return
    require(fresh, f"{name} 正在提交或缺少回执，核对蜂桥任务记录后用 collect --task-id 续接")
    snapshot(db, run)
    try:
        result = api("/v2/video_generation", body)
    except HTTPError as exc:
        if exc.code in (401, 402, 403, 413, 415, 422):
            with db:
                db.execute("DELETE FROM jobs WHERE clip=? AND task_id IS NULL AND nonce=?", (name, nonce))
            raise
        raise ValueError(f"{name} 创建结果待核对，请先查蜂桥任务记录。{explain(exc)}") from exc
    except (OSError, ValueError, http.client.HTTPException) as exc:
        raise ValueError(f"{name} 未取得创建回执，请先查蜂桥任务记录。{explain(exc)}") from exc
    task_id = result.get("task_id")
    require(isinstance(task_id, str) and ID.fullmatch(task_id), f"{name} 创建回执缺少有效 task_id，请核实原任务")
    record_task(db, name, nonce, task_id)
    task_state(db, run, name, "submitted")
    emit(clip=name, task_id=task_id, status="submitted")


def probe_clip(path):
    raw = subprocess.check_output(["ffprobe", "-v", "error", "-show_streams",
                                   "-show_format", "-of", "json", str(path)], stderr=subprocess.PIPE)
    info = json.loads(raw)
    video = next((s for s in info["streams"] if s["codec_type"] == "video"), None)
    require(video, f"{path.name} 缺少视频轨")
    duration = float(video.get("duration") or info["format"]["duration"])
    require(duration > 0, f"{path.name} 视频时长无效")
    audio = next((s for s in info["streams"] if s["codec_type"] == "audio"), None)
    return video, duration, audio


def check_mp4(path):
    # Check box boundaries even when ffprobe is not installed or no length was sent.
    size = path.stat().st_size
    boxes = set()
    with path.open("rb") as stream:
        while stream.tell() < size:
            start = stream.tell()
            header = stream.read(8)
            require(len(header) == 8, "MP4 文件头不完整")
            box = header[4:8]
            require(start or box == b"ftyp", "文件缺少 MP4 文件头")
            length = int.from_bytes(header[:4], "big")
            if length == 1:
                extended = stream.read(8)
                require(len(extended) == 8, "MP4 扩展长度不完整")
                length = int.from_bytes(extended, "big")
            elif length == 0:
                length = size - start
            end = start + length
            require(stream.tell() <= end <= size, "MP4 数据不完整")
            boxes.add(box)
            stream.seek(end)
    require({b"moov", b"mdat"} <= boxes, "MP4 缺少轨道信息或媒体数据")
    if shutil.which("ffprobe"):
        probe_clip(path)


def download(task_id, path):
    request = gateway_request(f"/v1/videos/{task_id}/content", "video/mp4")
    with OPENER.open(request, timeout=60) as response, output_file(path) as temp:
        require(response.status == 200, f"下载端点返回 HTTP {response.status}，需要完整视频")
        with temp.open("wb") as out:
            shutil.copyfileobj(response, out)
        length = response.headers.get("Content-Length")
        if length is not None and temp.stat().st_size != int(length):
            raise ConnectionError("MP4 下载不完整")
        check_mp4(temp)


def collect_one(db, run, shot, recovered_id=None):
    name = clip_name(shot)
    found = db.execute("SELECT task_id, nonce FROM jobs WHERE clip=?", (name,)).fetchone()
    require(found, f"{name} 尚未提交")
    recorded_id, nonce = found
    require(not recovered_id or recorded_id in (None, recovered_id), f"{name} 已绑定另一个任务 ID")
    task_id = recorded_id or recovered_id
    require(isinstance(task_id, str) and ID.fullmatch(task_id), f"{name} 尚无有效创建回执，请核实原任务")
    path = run / "clips" / (name + ".mp4")
    if recorded_id and path.is_file():
        try:
            check_mp4(path)
        except (ValueError, subprocess.SubprocessError):
            print(f"{name} 原片校验失败，重新下载同一任务", file=sys.stderr, flush=True)
        else:
            task_state(db, run, name, "downloaded")
            emit(clip=name, task_id=task_id, status="downloaded", file=str(path))
            return True
    result = api("/v2/query/video_generation/" + task_id)
    task = result.get("task", result)
    require(isinstance(task, dict) and task.get("id") == task_id, f"{name} 查询回执镜头 ID 不符")
    status = task.get("status")
    require(isinstance(status, str) and re.fullmatch(r"[A-Za-z_-]{1,40}", status),
            f"{name} 返回的任务状态无效")
    if not recorded_id:
        # Before the first upstream poll, only the gateway knows the model.
        model = task.get("model")
        if not model:
            video = api("/v1/videos/" + task_id)
            require(video.get("id") == task_id, f"{name} 任务号不符")
            model = video.get("model")
        require(model == MODEL and task.get("task_type", "generation") == "generation",
                f"{name} 仅能关联核实过的 MiniMax-H3 生成任务")
        record_task(db, name, nonce, task_id)
    detail = task.get("error") or ""
    if isinstance(detail, dict):
        detail = detail.get("message") or detail.get("code") or ""
    if task_state(db, run, name, status, detail):
        emit(clip=name, task_id=task_id, status=status)
    if status in ("queued", "running"):
        return False
    require(status == "succeeded", f"{task_id} {status} {safe_message(detail)}")
    download(task_id, path)
    task_state(db, run, name, "downloaded")
    emit(clip=name, task_id=task_id, status="downloaded", file=str(path))
    return True


ERRORS = (OSError, ValueError, sqlite3.Error, http.client.HTTPException, subprocess.SubprocessError)


def collect(db, run, shots, wait, recovered_id):
    deadline = time.monotonic() + wait
    failed = False
    reported = set()
    while shots:
        remaining = []
        interval = 15
        for shot in shots:
            try:
                if not collect_one(db, run, shot, recovered_id):
                    remaining.append(shot)
            except ERRORS as exc:
                message = f"{clip_name(shot)}  {explain(exc)}"
                if message not in reported:
                    reported.add(message)
                    failure(run, message)
                    print(message, file=sys.stderr, flush=True)
                if isinstance(exc, HTTPError):
                    transient = exc.code in (408, 429, 500, 502, 503, 504)
                    retry_after = exc.headers.get("Retry-After", "")
                    if retry_after.isdigit():
                        interval = max(interval, int(retry_after))
                else:
                    transient = isinstance(exc, (URLError, TimeoutError, ConnectionError, http.client.IncompleteRead))
                if transient:
                    remaining.append(shot)
                else:
                    failed = True
        shots = remaining
        if not shots or deadline - time.monotonic() < interval:
            break
        time.sleep(interval)
    if shots:
        rows = db.execute("SELECT j.clip, j.task_id, s.status FROM jobs j "
                          "LEFT JOIN job_state s USING(clip)").fetchall()
        pending = {clip_name(s) for s in shots}
        emit(remaining=len(shots), tasks=[r for r in rows if r[0] in pending][:6], next="collect")
    return 1 if failed else (2 if shots else 0)


def audio_filter(shot, stream, *, report=False):
    video, duration, audio = stream
    shift = shot.get("audio_shift_ms", 0)
    name = clip_name(shot)
    require(type(shift) is int, f"{name} 的 audio_shift_ms 须为整数毫秒")
    if audio is None:
        require(not shift, f"{name} 无音轨，无法调整声音")
        if report:
            print(f"{name}  无音轨")
        return None

    # Rebase both tracks to the first video frame, retaining the original delay.
    known = "start_time" in video and "start_time" in audio
    delay = float(audio["start_time"]) - float(video["start_time"]) if known else 0.0
    if report:
        original = f"{delay * 1000:+.1f} ms" if known else "未知，按 0 ms 处理"
        print(f"{name}  音轨起点相对首帧 {original}，手动调整 {shift:+d} ms")
    require(abs(shift) < duration * 1000, f"{name} 的音轨调整量须小于片长")
    offset = delay + shift / 1000
    require(offset < duration and offset + float(audio.get("duration", duration)) > 0,
            f"{name} 调整后音轨与画面无重叠")
    return (f"asetpts=PTS-STARTPTS+({offset:.9f})/TB,"
            "aresample=48000:first_pts=0,aformat=channel_layouts=stereo")


def edge_level(path, duration, audio, *, end):
    if audio is None:
        return None
    window = min(0.35, duration)
    start = duration - window if end else 0
    pcm = subprocess.check_output(["ffmpeg", "-nostdin", "-v", "error", "-i", str(path), "-map", "0:a:0",
                                   "-af", f"{audio},atrim=start={start:.9f}:duration={window:.9f}",
                                   "-ac", "1", "-ar", "16000", "-f", "f32le", "pipe:1"], stderr=subprocess.PIPE)
    energy = sum(sample * sample for (sample,) in struct.iter_unpack("<f", pcm))
    # join pads an audio track shorter than the video with silence.
    return 10 * math.log10(energy / max(1, round(16000 * window))) if energy else -math.inf


def report_audio_cuts(paths, streams, audio_filters):
    def level_text(level):
        if level is None:
            return "无音轨"
        return f"{level:.1f} dBFS" if math.isfinite(level) else "静音"

    elapsed = 0.0
    for i in range(1, len(paths)):
        elapsed += streams[i - 1][1]
        before = edge_level(paths[i - 1], streams[i - 1][1], audio_filters[i - 1], end=True)
        after = edge_level(paths[i], streams[i][1], audio_filters[i], end=False)
        delta = ""
        if all(level is not None and math.isfinite(level) for level in (before, after)):
            delta = f"，变化 {after - before:+.1f} dB"
        print(f"{elapsed:.3f}s  {paths[i - 1].stem} → {paths[i].stem}  "
              f"RMS {level_text(before)} → {level_text(after)}{delta}", flush=True)


def join(run, shots, output, *, check_audio=False):
    clips = run / "clips"
    require(output.suffix.lower() == ".mp4" and clips.resolve() not in output.resolve().parents,
            "成片输出须是 clips 目录外的 MP4")
    paths = [clips / (clip_name(s) + ".mp4") for s in shots]
    for path in paths:
        require(path.is_file(), f"缺少原片 {path.name}")
    require(shutil.which("ffmpeg") and shutil.which("ffprobe"), "拼片需要 FFmpeg 和 ffprobe")
    streams = [probe_clip(path) for path in paths]
    audio_filters = [audio_filter(shot, stream, report=check_audio) for shot, stream in zip(shots, streams)]
    if check_audio:
        report_audio_cuts(paths, streams, audio_filters)
    width, height = (streams[0][0][k] // 2 * 2 for k in ("width", "height"))
    sound = any(audio_filters)
    filters, labels = [], []
    cmd = ["ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error", "-y"]
    for i, (path, (_, duration, _)) in enumerate(zip(paths, streams)):
        cmd.extend(["-i", str(path)])
        filters.append(f"[{i}:v:0]setpts=PTS-STARTPTS,scale={width}:{height}:"
                       f"force_original_aspect_ratio=decrease:force_divisible_by=2,"
                       f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2,setsar=1,fps=24,format=yuv420p[v{i}]")
        labels.append(f"[v{i}]")
        if sound:
            audio = (f"[{i}:a:0]{audio_filters[i]},apad"
                     if audio_filters[i] else "anullsrc=r=48000:cl=stereo")
            filters.append(f"{audio},atrim=duration={duration:.6f}[a{i}]")
            labels.append(f"[a{i}]")
    filters.append("".join(labels) + f"concat=n={len(paths)}:v=1:a={int(sound)}[v]" + ("[a]" if sound else ""))
    cmd.extend(["-filter_complex", ";".join(filters), "-map", "[v]", "-c:v", "libx264", "-crf", "18"])
    if sound:
        cmd.extend(["-map", "[a]", "-c:a", "aac", "-b:a", "192k"])
    with output_file(output) as temp:
        subprocess.run(cmd + ["-movflags", "+faststart", str(temp)], check=True, stderr=subprocess.PIPE)
    checkpoint(run, done=f"已拼片 · {relative(run, output)}", output=relative(run, output))
    emit(output=str(output), width=width, height=height, audio=sound)


def preview(shot, body, note=""):
    payload = json.loads(body)
    roles = [item.get("role", "text") for item in payload["content"]]
    if note:
        roles.append(note)
    emit(clip=clip_name(shot), duration=payload["duration"], ratio=payload["ratio"],
         resolution=payload["resolution"], generate_audio=payload["generate_audio"], roles=roles)


def submit_shots(run, shots, dry_run):
    # Validate the entire selection before charging, keeping only one media payload in memory.
    ready = []
    waiting = False
    with tempfile.TemporaryDirectory() as folder:
        for shot in shots:
            source = shot.get("continue_from")
            frame = None
            note = ""
            if source:
                clip = run / "clips" / (source + ".mp4")
                note = f"接 {source} 的实际末帧"
                if not clip.is_file():
                    # Validate all known inputs, including a user-supplied last frame.
                    body = request_body(shot, run, awaiting_frame=True)
                    preview(shot, body, f"等待 {source} 原片作为 first_frame，下载后可提交")
                    waiting = True
                    continue
                frame = last_frame_url(clip)
            body = request_body(shot, run, inherited_frame=frame)
            if dry_run:
                preview(shot, body, note or "独立提交")
            else:
                payload = Path(folder) / (clip_name(shot) + ".json")
                payload.write_bytes(body)
                ready.append((shot, payload))
        if ready:
            with job_database(run) as db:
                for shot, payload in ready:
                    submit(db, run, shot, payload.read_bytes())
    return 2 if waiting and not dry_run else 0


def normalize_images(shot, run, base):
    # Older single-shot manifests used absolute paths even for project files.
    def local(value):
        return value if "://" in value else relative(run, base / Path(value).expanduser())

    for role in ("first_frame", "last_frame"):
        if role in shot:
            shot[role] = local(shot[role])
    if "reference_images" in shot:
        shot["reference_images"] = [local(value) for value in shot["reference_images"]]


def generate(run, args):
    prompt = args.prompt_file.read_text(encoding="utf-8-sig").rstrip("\n") if args.prompt_file else args.prompt
    shot = make_shot("01", "单镜头", prompt, args)
    for role in ("first_frame", "last_frame"):
        value = getattr(args, role)
        if value is not None:
            shot[role] = value
    if args.reference_image:
        shot["reference_images"] = args.reference_image
    normalize_images(shot, run, Path.cwd())
    body = request_body(shot, run)
    if args.dry_run:
        preview(shot, body)
        return 0
    try:
        write_manifest(run, [shot])
    except FileExistsError:
        existing = json.loads((run / "shots.json").read_text(encoding="utf-8-sig"))
        if isinstance(existing, list) and len(existing) == 1 and isinstance(existing[0], dict):
            existing[0].pop("audio_shift_ms", None)
            normalize_images(existing[0], run, run)
        require(existing == [shot], "目录已有不同的分镜。续查请用 collect，新短片请另选目录")
    with job_database(run) as db:
        submit(db, run, shot, body)
        return collect(db, run, [shot], args.wait, None)


def main():
    cli = Parser(description=__doc__)
    commands = cli.add_subparsers(dest="command", required=True)
    quick = commands.add_parser("generate", help="从一条提示词生成并下载一段视频")
    quick.add_argument("run", type=Path, help="这段视频的工作目录")
    prompt = quick.add_mutually_exclusive_group(required=True)
    prompt.add_argument("--prompt", help="单镜头提示词")
    prompt.add_argument("--prompt-file", type=Path, help="从本地 UTF-8 文本读取单镜头提示词")
    quick.add_argument("--first-frame", help="首帧图，本地路径或 HTTPS URL")
    quick.add_argument("--last-frame", help="尾帧图，本地路径或 HTTPS URL")
    quick.add_argument("--reference-image", action="append", help="参考图，可重复传入")
    quick.add_argument("--wait", type=int, default=1800, metavar="SECONDS", help="轮询等待秒数，默认 1800")
    plan = commands.add_parser("prepare", help="将单段 TXT 或分镜 Markdown 转成 shots.json")
    plan.add_argument("source", type=Path)
    plan.add_argument("run", type=Path)
    plan.add_argument("--use-storyboards", action="store_true",
                      help="用 RUN/storyboards 下按镜号命名的分镜图作为独立镜头的首帧（如 01.png）")
    for command, seconds, ratio in ((quick, 5, "16:9"), (plan, 15, "9:16")):
        command.add_argument("--duration", type=int, choices=range(4, 16), default=seconds)
        command.add_argument("--ratio", choices=RATIOS, default=ratio)
        command.add_argument("--resolution", choices=SIZES, default="768P")
        command.add_argument("--silent", action="store_true", help="生成静音视频")
    send = commands.add_parser("submit", help="创建所选镜头任务，已有回执可复用")
    poll = commands.add_parser("collect", help="查询所选任务并下载已完成的 MP4")
    merge = commands.add_parser("join", help="按清单顺序拼接已下载的镜头")
    for command in (send, poll, merge):
        command.add_argument("run", type=Path)
        command.add_argument("--shots", help="如 08 或 01-03,08；默认选择全部")
    for command in (quick, send):
        command.add_argument("--dry-run", action="store_true", help="离线校验输入并预览参数")
    poll.add_argument("--wait", type=int, default=0, metavar="SECONDS", help="等待预算，默认查询一次")
    poll.add_argument("--task-id", help="将已核实的蜂桥任务 ID 关联到单个缺回执的镜头")
    merge.add_argument("--output", type=Path, help="默认 RUN/episode.mp4")
    merge.add_argument("--check-audio", action="store_true", help="列出音轨起点、手动调整量和切点前后 350 毫秒的电平")
    args = cli.parse_args()
    args.run = args.run.resolve()
    try:
        return execute(args)
    except (KeyboardInterrupt, *ERRORS) as exc:
        message = "操作中断，请核对原任务后续做" if isinstance(exc, KeyboardInterrupt) else explain(exc)
        if not getattr(args, "dry_run", False):
            failure(args.run, message)
        print(message, file=sys.stderr)
        return 130 if isinstance(exc, KeyboardInterrupt) else 1


def execute(args):
    run = args.run
    if args.command in ("generate", "collect"):
        require(args.wait >= 0, "--wait 须为非负整数")
    if args.command == "generate":
        return generate(run, args)
    if args.command == "prepare":
        prepare(args)
        return 0
    shots = selected_shots(run, args.shots)
    if args.command == "join":
        join(run, shots, args.output or run / "episode.mp4", check_audio=args.check_audio)
        return 0
    if args.command == "collect":
        require((run / "jobs.sqlite3").is_file(), "该工作目录还没有任务记录")
        if args.task_id is not None:
            require(len(shots) == 1 and ID.fullmatch(args.task_id), "--task-id 需要一个有效 ID 和单个镜头")
        with job_database(run) as db:
            return collect(db, run, shots, args.wait, args.task_id)
    return submit_shots(run, shots, args.dry_run)


if __name__ == "__main__":
    sys.exit(main())
