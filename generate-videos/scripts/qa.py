#!/usr/bin/env python3
"""本地图片和视频审阅。命令只输出摘要，原始文件始终只读。"""
import hashlib
import io
import json
import math
from pathlib import Path
import re
import sqlite3
import subprocess
import sys

try:
    from PIL import Image, ImageDraw, ImageOps, UnidentifiedImageError
except ImportError:
    Image = None

from h3 import IMAGE_TYPES, explain, probe_clip, require
from project import (MB, Parser, budget, emit, failure, job_database, output_file, relative,
                     safe_message, settings, snapshot)

VIDEO_TYPES = {".mp4", ".mov", ".mkv", ".webm", ".m4v"}
BATCH = 6


def digest(path):
    result = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            result.update(block)
    return result.hexdigest()


def cached_path(run, folder, *recipe):
    key = hashlib.sha256(json.dumps(recipe, sort_keys=True).encode()).hexdigest()[:24]
    return run / "_work" / folder / (key + ".jpg")


def jpeg(image, path, quality, limit):
    # Reduce the dimensions if even the low end of the quality range is too large.
    with output_file(path) as temp:
        while True:
            image.save(temp, "JPEG", quality=quality, optimize=True)
            size = temp.stat().st_size
            if size <= limit:
                break
            if quality > 70:
                quality = 70
                continue
            require(max(image.size) > 96, "单图预算太低，无法保留可读画面")
            edge = max(96, int(max(image.size) * math.sqrt(limit / size) * .95))
            image.thumbnail((edge, edge), Image.Resampling.LANCZOS)


def thumbnail(image, edge, crop):
    image = ImageOps.exif_transpose(image)
    original = image.size
    if crop:
        x, y, w, h = crop
        require(x >= 0 and y >= 0 and w > 0 and h > 0 and x + w <= image.width
                and y + h <= image.height, "裁剪区域须在原始画面内，格式为 X Y 宽 高")
        image = image.crop((x, y, x + w, y + h))
    image.thumbnail((edge, edge), Image.Resampling.LANCZOS)
    if "A" in image.getbands() or "transparency" in image.info:
        background = Image.new("RGB", image.size, "#dddddd")
        rgba = image.convert("RGBA")
        background.paste(rgba, mask=rgba.getchannel("A"))
        return background, original
    return image.convert("RGB"), original


def contact_sheet(tiles, edge):
    # Landscape shots fit two columns of three, portrait shots three columns of two.
    count = len(tiles)
    wide = sum(img.width >= img.height for _, img in tiles) * 2 >= count
    cols = min(count, 2 if wide or count == 4 else 3)
    rows = math.ceil(count / cols)
    bar = max(24, edge // 40)
    ratio = sum(img.width / img.height for _, img in tiles) / count
    cell_w = int(min(edge / cols, (edge / rows - bar) * ratio))
    cell_h = int(min(edge / rows, cell_w / ratio + bar))
    require(min(cell_w, cell_h - bar) > 8, "画幅过窄，请单独预览或增大拼图尺寸")
    sheet = Image.new("RGB", (cols * cell_w, rows * cell_h), "#181c23")
    for i, (label, img) in enumerate(tiles):
        x, y = (i % cols) * cell_w, (i // cols) * cell_h
        tile = ImageOps.contain(img, (cell_w - 6, cell_h - bar - 4), Image.Resampling.LANCZOS)
        sheet.paste(tile, (x + (cell_w - tile.width) // 2, y + (cell_h - bar - tile.height) // 2))
        # The bundled bitmap font works without system fonts, including on headless hosts.
        tag = Image.new("L", (len(label) * 7 + 4, 14))
        ImageDraw.Draw(tag).text((2, 1), label, fill=255)
        tag = ImageOps.contain(tag, (cell_w - 8, bar - 3), Image.Resampling.NEAREST)
        sheet.paste("#ffffff", (x + 4, y + cell_h - bar), tag)
    return sheet


def decoded_frame(path, second=None):
    seek = [] if second is None else ["-ss", f"{second:.6f}"]
    data = subprocess.check_output(["ffmpeg", "-nostdin", "-v", "error", *seek, "-i", str(path),
                                    "-map", "0:v:0", "-frames:v", "1", "-f", "image2pipe",
                                    "-c:v", "png", "pipe:1"], stderr=subprocess.PIPE)
    require(data, f"{path.name} 该时间没有可用画面，请提前取帧")
    return Image.open(io.BytesIO(data))


def video_sheet(path, edge, cfg, crop, times):
    video, length, audio = probe_clip(path)
    samples = times or [max(0, min(length * f, length - .15)) for f in (.03, .25, .5, .75, .97)]
    require(1 <= len(samples) <= BATCH and all(0 <= t < length for t in samples),
            "每次选片内 1–6 个时间点，单位为秒")
    tiles = []
    for second in sorted(set(samples)):
        with decoded_frame(path, second) as frame:
            tile, _ = thumbnail(frame, edge, crop)
            tiles.append((f"{second:.2f}s", tile))
    info = dict(width=video["width"], height=video["height"], duration=round(length, 3),
                audio=bool(audio), codec=video.get("codec_name"), times=sorted(set(samples)))
    return contact_sheet(tiles, cfg["sheet"]), info


def load_asset(db, key):
    row = db.execute("SELECT data FROM assets WHERE path=?", (key,)).fetchone()
    return json.loads(row[0]) if row else None


def save_asset(db, key, data):
    db.execute("INSERT OR REPLACE INTO assets VALUES (?,?)",
               (key, json.dumps(data, ensure_ascii=False)))


def paths(run, supplied):
    selected = {}
    for value in supplied or ["characters", "storyboards"]:
        path = (run / value).resolve()
        if not supplied and not path.exists():
            continue
        files = sorted(path.iterdir()) if path.is_dir() else [path]
        for item in files:
            if item.suffix.lower() in IMAGE_TYPES or item.suffix.lower() in VIDEO_TYPES:
                require(item.is_file(), f"找不到文件 {item.name}")
                require(not any((run / "_work" / d).resolve() in item.resolve().parents
                                for d in ("qa", "previews")), "scan 只接受原始素材")
                selected[relative(run, item)] = item
            elif not path.is_dir():
                raise ValueError(f"不支持的素材 {item.name}")
    require(selected, "未找到可审阅的素材")
    return selected


def verify_sources(db, run, mapping):
    for key, sha in mapping.items():
        item = load_asset(db, key)
        require(item and item["sha256"] == sha == digest(run / key),
                f"{key} 已变化，请重新 scan 并审阅")
        yield key, item


def make_preview(path, dest, cfg, args, limit):
    edge = cfg["detail" if args.detail or args.crop or args.times else "normal"]
    if path.suffix.lower() in VIDEO_TYPES:
        image, info = video_sheet(path, edge, cfg, args.crop, args.times)
    else:
        try:
            raw = Image.open(path)
        except UnidentifiedImageError:
            if path.suffix.lower() not in (".heic", ".heif"):
                raise
            raw = decoded_frame(path)
        with raw:
            image, (width, height) = thumbnail(raw, edge, args.crop)
        info = dict(width=width, height=height)
        limit = min(limit, cfg["target_kb"] * 1000)
    jpeg(image, dest, cfg["quality"], limit)
    return info


def scan(db, run, cfg, args):
    selected = paths(run, args.files)
    detail = bool(args.detail or args.crop or args.times)
    require(not detail or len(selected) == 1, "请仅对单个异常素材做详细检查")
    require(not args.times or next(iter(selected.values())).suffix.lower() in VIDEO_TYPES,
            "--times 需要一个视频文件")
    if budget(db, cfg)["mode"] != "normal":
        cfg = dict(cfg, normal=min(384, cfg["normal"]), detail=min(640, cfg["detail"]),
                   sheet=min(1280, cfg["sheet"]), quality=min(70, cfg["quality"]))
    limit = int(cfg["single_mb"] * MB) // 4 * 3
    made = skipped = 0
    images, queue, metadata = [], [], []
    for number, (key, path) in enumerate(selected.items(), 1):
        sha = digest(path)
        item = load_asset(db, key)
        if not item or item["sha256"] != sha:
            item = dict(sha256=sha, size=path.stat().st_size, checked=False,
                        result="", issues="", regenerate=False)
            # Even a corrupt replacement invalidates the previous sign-off.
            with db:
                save_asset(db, key, item)
        elif item["checked"] and not (args.recheck or detail):
            skipped += 1
            continue
        video = path.suffix.lower() in VIDEO_TYPES
        preview = cached_path(run, "qa" if video else "previews",
                              key, sha, cfg, detail, args.crop, args.times)
        if not preview.is_file() or "width" not in item:
            info = make_preview(path, preview, cfg, args, limit)
            if detail and video:
                info["detail_times"] = info.pop("times")
            item.update(info)
            made += 1
        if detail:
            item["detail"] = relative(run, preview)
        if not detail or "preview" not in item:
            item["preview"] = relative(run, preview)
        with db:
            save_asset(db, key, item)
        if video or detail:
            queue.append(relative(run, preview))
            if len(metadata) < BATCH:
                metadata.append({k: item[k] for k in ("width", "height", "duration", "audio", "codec")
                                 if k in item})
        else:
            match = re.search(r"\d+", path.stem)
            label = match[0] if match else f"{number:02d}"
            images.append(dict(label=label, path=key, sha256=sha, preview=item["preview"]))
    for start in range(0, len(images), BATCH):
        batch = images[start:start+BATCH]
        if len(batch) == 1:
            queue.append(batch[0]["preview"])
            continue
        sheet = cached_path(run, "qa", batch)
        if not sheet.is_file() or not sheet.with_suffix(".json").is_file():
            tiles = []
            for index, entry in enumerate(batch, 1):
                with Image.open(run / entry["preview"]) as img:
                    tiles.append((f"{index}  #{entry['label']}", img.convert("RGB")))
            jpeg(contact_sheet(tiles, cfg["sheet"]), sheet, cfg["quality"], limit)
            with output_file(sheet.with_suffix(".json")) as temp:
                temp.write_text(json.dumps(batch, ensure_ascii=False), encoding="utf-8")
        queue.append(relative(run, sheet))
    state = snapshot(db, run)
    emit(total=len(selected), generated=made, checked_skipped=skipped,
         reused=len(selected)-made-skipped, pending=len(queue), review=queue[:BATCH],
         metadata=metadata, mode=state["mode"], estimated_bytes=state["estimated_bytes"])


def sources(db, run, path):
    """Resolve a review artifact back to the exact source version it depicts."""
    key = relative(run, path)
    if (run / "_work/qa") in path.parents and path.with_suffix(".json").is_file():
        entries = json.loads(path.with_suffix(".json").read_text(encoding="utf-8"))
        return {entry["path"]: entry["sha256"] for entry in entries}
    if (run / "_work/qa") in path.parents or (run / "_work/previews") in path.parents:
        for source, raw in db.execute("SELECT path,data FROM assets"):
            item = json.loads(raw)
            if key in (item.get("preview"), item.get("detail")):
                return {source: item["sha256"]}
        raise ValueError("预览已过期，请重新 scan 原素材")
    item = load_asset(db, key)
    require(item, f"请先 scan 原素材 {path.name}")
    return {key: item["sha256"]}


def mark(db, run, args):
    results = {}
    for name in args.files:
        for key, sha in sources(db, run, (run / name).resolve()).items():
            require(results.get(key, sha) == sha, "同一素材有不同版本，请核对后分别登记")
            results[key] = sha
    with db:
        for key, item in verify_sources(db, run, results):
            require("preview" in item, "素材未能完成解码，不能标记为已检查")
            item.update(checked=True, result=safe_message(args.result),
                        issues=safe_message(args.issues), regenerate=args.regenerate)
            save_asset(db, key, item)
    snapshot(db, run)
    emit(checked=len(results), regenerate=args.regenerate)


def view(db, run, cfg, args):
    path = (run / args.file).resolve()
    require(path.is_file() and path.suffix.lower() in IMAGE_TYPES, "只能登记单张本地图片")
    generated = any((run / "_work" / d) in path.parents for d in ("qa", "previews"))
    require(args.seen or generated or args.reason, "原图须先 scan，确需单张原图时给出 --reason")
    mapping = sources(db, run, path) if generated and not args.seen else {}
    verified = list(verify_sources(db, run, mapping))
    amount = 4 * ((path.stat().st_size + 2) // 3)
    sha = digest(path)
    reason = ""
    with db:
        db.execute("BEGIN IMMEDIATE")
        state = budget(db, cfg)
        session = state["session"]
        previous = db.execute("SELECT count FROM views WHERE session=? AND digest=?",
                              (session, sha)).fetchone()
        projected = state["estimated_bytes"] + amount
        if not args.seen:
            if projected >= cfg["handoff_mb"] * MB:
                reason = "已保存进度，请切换新会话继续"
            elif projected >= cfg["text_mb"] * MB and not args.reason:
                reason = "优先复用文字记录和路径"
            elif amount > cfg["single_mb"] * MB and (generated or not args.reason):
                reason = "超出单次预算，请缩小或裁剪"
            elif previous and not args.reason:
                reason = "已登记过此图，请复用记录"
            elif verified and all(item["checked"] and item.get("detail") != relative(run, path)
                                  for _, item in verified) and not args.reason:
                reason = "已检查，请复用记录或说明复核原因"
        if not reason:
            db.execute("INSERT OR REPLACE INTO views VALUES (?,?,?,?)",
                       (session, sha, amount, (previous[0] if previous else 0) + 1))
        state = budget(db, cfg)
    snapshot(db, run)
    if state["mode"] == "handoff":
        reason = "已保存进度，请切换新会话继续"
    emit(allow=not reason and not args.seen, accounted=args.seen or not reason,
         file=str(path) if not reason and not args.seen else None,
         sources=list(mapping), image_bytes=amount, notice=reason, **state)


def status(db, run, args):
    keys = [relative(run, run / f) for f in args.files]
    if not keys:
        keys = [r[0] for r in db.execute("SELECT path FROM assets ORDER BY path LIMIT ?", (BATCH,))]
    emit(records=[dict(path=key, data=load_asset(db, key)) for key in keys[:BATCH]],
         **budget(db, settings(run)))


def main():
    parser = Parser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    build = commands.add_parser("scan", help="按内容复用缓存，生成待查预览或拼图")
    book = commands.add_parser("view", help="在模型读图前登记一次，严格遵循 allow")
    save = commands.add_parser("mark", help="审阅后记录结论，可传整张拼图或原文件名")
    read = commands.add_parser("status", help="读取最多六条素材记录")
    for cmd in (build, book, save, read):
        cmd.add_argument("run", type=Path)
    for cmd in (build, save, read):
        cmd.add_argument("files", nargs="+" if cmd is save else "*", help="相对项目根的路径或绝对路径")
    build.add_argument("--detail", action="store_true", help="详细检查一张")
    build.add_argument("--crop", type=int, nargs=4, metavar=("X", "Y", "W", "H"))
    build.add_argument("--times", type=float, nargs="+", help="定点抽帧，最多六个秒数")
    build.add_argument("--recheck", action="store_true", help="包含已审素材")
    book.add_argument("file")
    book.add_argument("--reason", help="说明必要的重复、原图或详情检查")
    book.add_argument("--seen", action="store_true", help="补记工具已自动回传的图片，禁止再次打开")
    save.add_argument("--result", required=True)
    save.add_argument("--issues", default="")
    save.add_argument("--regenerate", action="store_true")
    args = parser.parse_args()
    run = args.run.resolve()
    try:
        require(run.is_dir(), "项目不存在，请核对原目录")
        with job_database(run) as db:
            cfg = settings(run)
            if args.command == "scan":
                require(Image is not None, "本地预览需要 Pillow 9.1+，请在当前 Python 环境安装")
                scan(db, run, cfg, args)
            elif args.command == "mark":
                mark(db, run, args)
            elif args.command == "view":
                view(db, run, cfg, args)
            else:
                status(db, run, args)
    except (OSError, ValueError, sqlite3.Error, subprocess.SubprocessError, KeyboardInterrupt) as exc:
        message = "审阅中断，请重新 scan 原素材" if isinstance(exc, KeyboardInterrupt) else explain(exc)
        failure(run, message)
        sys.exit(message)


if __name__ == "__main__":
    main()
