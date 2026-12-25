"""Local FFmpeg tools used by the video team."""
import argparse
import json
import math
from pathlib import Path
import re
import shutil
import subprocess
import sys
import time
from tempfile import TemporaryDirectory

IMAGE_TYPES = {".png", ".jpg", ".jpeg", ".webp", ".bmp"}
VIDEO_TYPES = {".mp4", ".m4v", ".mkv", ".mov", ".avi", ".webm", ".ts", ".mts", ".m2ts", ".flv", ".wmv", ".mxf"}


def run(args, *, cwd=None, timeout=None, cancelled=None):
    if cancelled is not None and cancelled.is_set():
        raise RuntimeError("已取消剪辑")
    deadline = time.monotonic() + timeout if timeout is not None else None
    with subprocess.Popen(args, cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                          creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)) as process:
        while True:
            try:
                stdout, stderr = process.communicate(timeout=.25 if cancelled is not None else timeout)
                break
            except subprocess.TimeoutExpired:
                if cancelled is not None and cancelled.is_set():
                    process.kill()
                    process.communicate()
                    raise RuntimeError("已取消剪辑") from None
                if deadline is not None and time.monotonic() >= deadline:
                    process.kill()
                    process.communicate()
                    raise subprocess.TimeoutExpired(args, timeout) from None
        result = subprocess.CompletedProcess(args, process.returncode, stdout, stderr)
    if result.returncode:
        raise ValueError(result.stderr.decode("utf-8", "replace")[-1800:] or "媒体读取失败")
    return result


def probe(source, cancelled=None):
    path = Path(source).resolve(strict=True)
    raw = run([
        "ffprobe", "-v", "error", "-show_entries",
        "format=duration:stream=codec_type,codec_name,width,height,duration,avg_frame_rate,channels:stream_disposition=attached_pic:stream_side_data=rotation",
        "-of", "json", str(path),
    ], timeout=20, cancelled=cancelled)
    info = json.loads(raw.stdout)
    streams = info["streams"]
    video = next((s for s in streams if s["codec_type"] == "video" and not s.get("disposition", {}).get("attached_pic")), {})
    audio = next((s for s in streams if s["codec_type"] == "audio"), {})
    rotation = next((s["rotation"] for s in video.get("side_data_list", []) if "rotation" in s), 0)
    width, height = video.get("width"), video.get("height")
    if abs(rotation) % 180 == 90:
        width, height = height, width
    return {
        "file": str(path), "seconds": float(video.get("duration") or info["format"].get("duration") or 0),
        "video": video.get("codec_name"), "width": width, "height": height,
        "fps": video.get("avg_frame_rate"), "audio": audio.get("codec_name"), "channels": audio.get("channels"),
    }


def review_copy(source, limit, cancelled):
    """Fit an oversized source into a single ACP resource, keeping the whole timeline."""
    info = probe(source)
    duration = info["seconds"]
    if not info["video"] or duration <= 0 or not math.isfinite(duration):
        raise ValueError("没有可核实的原片时长，无法生成全时长审片副本")
    # Allow headroom for the container, AAC overhead and one VBV buffer.
    kbps = int(limit * 8 * 0.85 / (duration + 1) / 1000)
    audio_rate = min(96, max(16, kbps // 4)) if info["audio"] else 0
    video_rate = min(12000, kbps - audio_rate)
    if video_rate <= 0:
        raise ValueError("视频过长，音视频无法同时装入一个 ACP 资源")
    edge = min(1280, max(info["width"], info["height"]))
    scale = f"scale={edge}:{edge}:force_original_aspect_ratio=decrease:force_divisible_by=2"
    command = ["ffmpeg", "-nostdin", "-v", "error", "-xerror", "-n", "-i", info["file"],
               "-map", "0:V:0", "-vf", scale, "-c:v", "libx264", "-threads", "2", "-preset", "veryfast",
               "-pix_fmt", "yuv420p", "-crf", "22", "-maxrate", f"{video_rate}k", "-bufsize", f"{video_rate}k"]
    if audio_rate:
        command += ["-map", "0:a:0", "-c:a", "aac", "-b:a", f"{audio_rate}k", "-ac", "2"]
    with TemporaryDirectory(prefix="gah-review-copy-") as folder:
        output = Path(folder) / "review.mp4"
        deadline = time.monotonic() + 300
        with subprocess.Popen(command + ["-movflags", "+faststart", str(output)],
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                              creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)) as process:
            while process.poll() is None:
                if cancelled.wait(0.25) or time.monotonic() >= deadline:
                    process.kill()
                    raise RuntimeError("生成审片副本已取消或超时")
            if process.returncode or output.stat().st_size > limit:
                raise ValueError("未能生成符合 ACP 大小限制的全时长审片副本")
        result = probe(output)
        if (not result["video"] or abs(result["seconds"] - duration) > 0.12
                or bool(info["audio"]) != bool(result["audio"])):
            raise ValueError("审片副本时长或音轨与原片不符，已停止发送")
        return output.read_bytes(), duration


def frame(path, at, width=640, timeout=15):
    result = run([
        "ffmpeg", "-nostdin", "-v", "error", "-ss", str(at), "-i", str(path), "-map", "0:V:0",
        "-frames:v", "1", "-vf", f"scale={width}:{width}:force_original_aspect_ratio=decrease",
        "-c:v", "mjpeg", "-q:v", "3", "-f", "image2pipe", "pipe:1",
    ], timeout=timeout)
    if not result.stdout:
        raise ValueError(f"{at} 秒未取到画面")
    return result.stdout


def frames(source, output, times):
    info = probe(source)
    if not info["video"]:
        raise ValueError("素材没有视频轨道")
    folder = Path(output).resolve()
    folder.mkdir(parents=True, exist_ok=True)
    if not times:
        times = [round(info["seconds"] * (i + 0.5) / 6, 3) for i in range(6)]
    results = []
    for at in times:
        target = folder / f"{Path(source).stem}-{at:.3f}s.jpg"
        target.write_bytes(frame(info["file"], at))
        results.append(str(target))
    return results


def seconds(value):
    value = float(value)
    if not math.isfinite(value) or value < 0:
        raise ValueError("时间须为非负秒数")
    return value


def stamp(value):
    minutes, ticks = divmod(round(value * 100), 6000)
    hours, minutes = divmod(minutes, 60)
    return f"{hours:02d}:{minutes:02d}:{ticks // 100:02d},{ticks % 100:02d}0"


def subtitles(path, entries, duration):
    lines = []
    for index, entry in enumerate(entries, 1):
        start, end = seconds(entry["start"]), seconds(entry["end"])
        if not start < end <= duration + 0.05:
            raise ValueError(f"字幕超出成片时间范围 {start}–{end} / {duration:.3f}s")
        text = str(entry["text"]).strip().replace("{", "｛").replace("}", "｝")
        lines.extend([str(index), f"{stamp(start)} --> {stamp(end)}", text, ""])
    path.write_text("\n".join(lines), encoding="utf-8-sig")


def render(source, output):
    """Read an agent-authored edit decision list. Resolve relative inputs next to the JSON."""
    plan = Path(source).resolve(strict=True)
    spec = json.loads(plan.read_text(encoding="utf-8-sig"))
    target = Path(output).resolve()
    if target.suffix.lower() != ".mp4" or target.exists():
        raise ValueError("请选择新的 .mp4 文件名，已有文件会保留")
    width, height, fps = (int(spec[key]) for key in ("width", "height", "fps"))
    if not (width > 0 and height > 0 and width % 2 == height % 2 == 0 and 0 < fps <= 240):
        raise ValueError("画幅须为正偶数，帧率须在 1–240 之间")
    scaling = {
        "crop": f"scale={width}:{height}:force_original_aspect_ratio=increase,crop={width}:{height}",
        "pad": f"scale={width}:{height}:force_original_aspect_ratio=decrease,pad={width}:{height}:(ow-iw)/2:(oh-ih)/2",
    }[spec.get("fit", "pad")]
    command = ["ffmpeg", "-nostdin", "-v", "error", "-xerror", "-n"]
    filters, pairs, metadata = [], [], {}
    duration = 0.0
    for index, clip in enumerate(spec["clips"]):
        path = (plan.parent / clip["src"]).resolve(strict=True)
        if path not in metadata:
            metadata[path] = probe(path)
        info = metadata[path]
        start = seconds(clip.get("in", 0))
        end = seconds(clip.get("out", info["seconds"]))
        if not info["video"] or end - start < 1 / fps or end > info["seconds"] + 0.05:
            raise ValueError(f"镜头 {index + 1} 的可用视频范围为 0–{info['seconds']}s")
        length = end - start
        duration += length
        command += ["-ss", str(start), "-t", str(length), "-i", str(path)]
        filters.append(f"[{index}:V:0]setpts=PTS-STARTPTS,{scaling},setsar=1,fps={fps},format=yuv420p[v{index}]")
        if info["audio"] and not clip.get("mute"):
            audio = f"[{index}:a:0]aresample=48000,aformat=channel_layouts=stereo,apad"
        else:
            audio = "anullsrc=r=48000:cl=stereo"
        filters.append(f"{audio},atrim=duration={length},asetpts=PTS-STARTPTS[a{index}]")
        pairs.append(f"[v{index}][a{index}]")
    if not pairs:
        raise ValueError("剪辑清单为空")
    filters.append("".join(pairs) + f"concat=n={len(pairs)}:v=1:a=1[cut][sound]")
    video, audio = "[cut]", "[sound]"
    if spec.get("music"):
        music = (plan.parent / spec["music"]).resolve(strict=True)
        volume = float(spec.get("music_volume", 0.18))
        if not 0 <= volume <= 1:
            raise ValueError("music_volume 应在 0 到 1 之间")
        command += ["-stream_loop", "-1", "-i", str(music)]
        filters.append(f"[{len(pairs)}:a:0]volume={volume}[bgm]")
        filters.append("[sound][bgm]amix=inputs=2:duration=first:normalize=0,alimiter=limit=0.95:latency=1[mix]")
        audio = "[mix]"
    target.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=target.parent) as temp:
        work = Path(temp)
        if spec.get("captions"):
            subtitles(work / "captions.srt", spec["captions"], duration)
            style = f"FontName=Microsoft YaHei,FontSize={round(20 * min(width / height, 1))},MarginV=32,Outline=1,Shadow=0"
            filters.append(f"[cut]subtitles=captions.srt:force_style='{style}'[captioned]")
            video = "[captioned]"
        command += ["-filter_complex", ";".join(filters), "-map", video, "-map", audio,
                    "-c:v", "libx264", "-preset", "veryfast", "-crf", "18", "-pix_fmt", "yuv420p",
                    "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", "cut.mp4"]
        run(command, cwd=work)
        result = work / "cut.mp4"
        info = probe(result)
        if not info["video"] or abs(info["seconds"] - duration) > max(0.12, len(pairs) / fps):
            raise ValueError(f"导出时长与剪辑清单不符，预期 {duration:.3f}s，实际 {info['seconds']}s")
        publish(result, target)
    return {**info, "file": str(target)}


def publish(result, target):
    """Publish a complete file without replacing any concurrently created output."""
    try:
        target.hardlink_to(result)
    except FileExistsError:
        raise
    except OSError:  # e.g. removable drives without hard link support
        with result.open("rb") as src, target.open("xb") as dst:
            try:
                shutil.copyfileobj(src, dst)
                dst.flush()
            except OSError:
                dst.close()
                target.unlink(missing_ok=True)
                raise


def sheet(sources, output, count=9):
    """One contact-sheet image for a quick look: frames of a video, or a set of images."""
    target = Path(output).resolve()
    if target.suffix.lower() not in (".jpg", ".jpeg", ".png"):
        raise ValueError("拼版图请用 .jpg 或 .png")
    paths = []
    for source in sources:
        path = Path(source).resolve(strict=True)
        if path.is_dir():
            paths += sorted(p for p in path.iterdir() if p.suffix.lower() in IMAGE_TYPES)
        else:
            paths.append(path)
    if not paths:
        raise ValueError("没有可拼版的视频或图片")
    with TemporaryDirectory(prefix="gah-sheet-") as temp:
        work, legend = Path(temp), []
        if len(paths) == 1 and paths[0].suffix.lower() not in IMAGE_TYPES:
            info = probe(paths[0])
            if not info["video"]:
                raise ValueError("素材没有视频轨道")
            count = max(1, min(int(count), 16))
            for index in range(count):
                at = round(info["seconds"] * (index + 0.5) / count, 2)
                (work / f"{index:03d}.jpg").write_bytes(frame(info["file"], at, width=480))
                legend.append(f"{at}s")
        else:
            for index, path in enumerate(paths[:16]):
                (work / f"{index:03d}.jpg").write_bytes(frame(path, 0, width=480))
                legend.append(path.name)
        tiles = len(legend)
        columns = 1 if tiles == 1 else 2 if tiles <= 4 else 3 if tiles <= 9 else 4
        rows = math.ceil(tiles / columns)
        first = probe(work / "000.jpg")
        cell_w, cell_h = first["width"] // 2 * 2, first["height"] // 2 * 2
        run(["ffmpeg", "-nostdin", "-v", "error", "-y", "-framerate", "1", "-i", "%03d.jpg", "-vf",
             f"scale={cell_w}:{cell_h}:force_original_aspect_ratio=decrease,pad={cell_w}:{cell_h}:(ow-iw)/2:(oh-ih)/2,"
             f"tile={columns}x{rows}:padding=6:margin=6:color=0x202020", "-frames:v", "1", "-update", "1",
             str(target)], cwd=work, timeout=60)
    return {"file": str(target), "grid": f"{columns}x{rows}", "tiles": legend,
            "order": "从左到右、从上到下"}


def check(source, cancelled=None):
    info = probe(source, cancelled)
    if not info["video"] or not info["seconds"]:
        raise ValueError("成片没有有效视频轨")
    command = ["ffmpeg", "-nostdin", "-hide_banner", "-nostats", "-xerror", "-i", info["file"],
               "-map", "0:V:0", "-vf", "blackdetect=d=0.3:pix_th=0.05"]
    if info["audio"]:
        command += ["-map", "0:a:0", "-af", "silencedetect=n=-48dB:d=0.6,volumedetect"]
    log = run(command + ["-f", "null", "-"], cancelled=cancelled).stderr.decode("utf-8", "replace")
    findings = re.findall(r"(?:black_start|silence_start|silence_end|mean_volume|max_volume):[^\r\n]+", log)
    return {**info, "decode": "ok", "signals": findings[:80], "total_signals": len(findings)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    actions = parser.add_subparsers(dest="action", required=True)
    for name in ("probe", "frames", "render", "check", "build"):
        sub = actions.add_parser(name)
        sub.add_argument("source")
        if name in ("frames", "render", "build"):
            sub.add_argument("output")
        if name == "frames":
            sub.add_argument("times", nargs="*", type=seconds)
    sub = actions.add_parser("sheet")
    sub.add_argument("sources", nargs="+")
    sub.add_argument("output")
    sub.add_argument("--count", type=int, default=9)
    actions.add_parser("voices")
    args = vars(parser.parse_args())
    action = args.pop("action")
    if action in ("build", "voices"):
        import storyboard
        result = storyboard.build(args["source"], args["output"]) if action == "build" else storyboard.voices()
    else:
        result = {"probe": probe, "frames": frames, "render": render, "check": check, "sheet": sheet}[action](**args)
    print(json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    try:
        main()
    except (ValueError, OSError, KeyError, TypeError, subprocess.TimeoutExpired) as exc:
        sys.exit(str(exc))
