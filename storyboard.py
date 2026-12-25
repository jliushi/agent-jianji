"""Storyboard compiler: narration, stills, footage and on-screen text in, one MP4 out.

Agents choose the shots and write the words. ``build`` turns their storyboard.json into a
finished video with one command: voice-over, camera motion on stills, transitions, captions,
music ducked under the voice and loudness normalisation. Every scene is cached, so a revision
only re-renders the scenes that changed.
"""
import asyncio
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import math
import os
from pathlib import Path
import re
import shutil
import time
from tempfile import TemporaryDirectory

try:
    from . import media
except ImportError:  # run as a script next to media.py
    import media

VERSION = 2  # bump when rendering changes, so cached scenes are rebuilt
SIZES = {"9:16": (1080, 1920), "16:9": (1920, 1080), "1:1": (1080, 1080), "3:4": (1080, 1440), "4:3": (1440, 1080)}
DEFAULT_VOICE = "zh-CN-YunxiNeural"
MOTIONS = ("in", "out", "left", "right", "up", "down", "none")
AUTO_MOTION = ("in", "right", "out", "left")
FITS = ("crop", "pad", "blur")
TEXT_STYLES = ("title", "big", "lower", "subtitle")
PLAN_KEYS = {"title", "size", "fps", "voice", "rate", "captions", "caption_style", "transition",
             "transition_seconds", "music", "music_volume", "scenes", "audio_mode", "source_captions"}
SCENE_KEYS = {"narration", "text", "text_style", "seconds", "fit", "visual"}
VISUAL_KEYS = {"video", "image", "color", "prompt", "in", "out", "speed", "audio", "focus", "focus_y", "motion", "fit", "track"}
NOTE_KEYS = {"id", "name", "note", "notes", "comment", "style"}  # free-form, ignored
CAPTION_STYLES = ("bold", "clean", "variety")
TRANSITIONS = {
    "cut", "fade", "fadeblack", "fadewhite", "dissolve", "slideleft", "slideright", "slideup", "slidedown",
    "smoothleft", "smoothright", "smoothup", "smoothdown", "wipeleft", "wiperight", "wipeup", "wipedown",
    "circleopen", "circleclose", "radial", "zoomin", "hblur", "pixelize", "distance",
}
TICKS = 10_000_000  # edge-tts offsets are in 100 ns units
BREAKS = "，。！？；：、,.!?;:…"
STRIP = "，。、；：,.;:… "
ENCODE = ["-c:v", "libx264", "-preset", "veryfast", "-crf", "16", "-pix_fmt", "yuv420p",
          "-c:a", "pcm_s16le", "-ar", "48000", "-ac", "2"]


def digest(value):
    return hashlib.sha1(json.dumps(value, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()[:16]


def number(value, label, low=None, high=None):
    try:
        value = float(value)
    except (TypeError, ValueError):
        raise ValueError(f"{label} 应为数字") from None
    if not math.isfinite(value) or (low is not None and value < low) or (high is not None and value > high):
        raise ValueError(f"{label} 应在 {low}–{high} 之间")
    return value


def frame_size(value):
    value = str(value or "1080x1920").strip().lower().replace("×", "x").replace("*", "x")
    if value in SIZES:
        return SIZES[value]
    match = re.fullmatch(r"(\d{3,4})x(\d{3,4})", value)
    if not match:
        raise ValueError("size 应为 1080x1920、1920x1080、1080x1080 或 9:16、16:9、1:1")
    width, height = int(match[1]), int(match[2])
    if not (240 <= width <= 3840 and 240 <= height <= 3840 and width % 2 == height % 2 == 0):
        raise ValueError("size 的宽高应为 240–3840 之间的偶数")
    return width, height


def color(value):
    value = str(value or "#1d2b53").strip()
    if not re.fullmatch(r"#?[0-9a-fA-F]{6}", value):
        raise ValueError("color 应为 #RRGGBB")
    return value.lstrip("#").lower()


def shade(hex_color, factor):
    channels = [int(hex_color[i:i + 2], 16) for i in (0, 2, 4)]
    return "".join(f"{max(0, min(255, round(c * factor))):02x}" for c in channels)


def load(plan_path, cancelled=None):
    """Validate the storyboard and resolve every file. Errors name the scene to fix."""
    plan = Path(plan_path).resolve(strict=True)
    try:
        spec = json.loads(plan.read_text(encoding="utf-8-sig"))
    except json.JSONDecodeError as exc:
        raise ValueError(f"storyboard 不是有效 JSON：第 {exc.lineno} 行 {exc.msg}") from None
    if not isinstance(spec, dict) or not isinstance(spec.get("scenes"), list) or not spec["scenes"]:
        raise ValueError("storyboard 需要非空的 scenes 列表")
    unknown = set(spec) - PLAN_KEYS - NOTE_KEYS
    if unknown:
        raise ValueError(f"storyboard 顶层不认识的字段 {'、'.join(sorted(unknown))}；可用 " + "、".join(sorted(PLAN_KEYS)))
    width, height = frame_size(spec.get("size"))
    fps = int(number(spec.get("fps", 30), "fps", 10, 60))
    transition = str(spec.get("transition") or "fade").strip().lower()
    if transition not in TRANSITIONS:
        raise ValueError("transition 可用：" + "、".join(sorted(TRANSITIONS)))
    overlap = 0.0 if transition == "cut" else number(spec.get("transition_seconds", 0.3), "transition_seconds", 0.1, 1.5)
    caption_style = str(spec.get("caption_style") or "bold")
    if caption_style not in CAPTION_STYLES:
        raise ValueError("caption_style 可用：" + "、".join(CAPTION_STYLES))
    voice = spec.get("voice", DEFAULT_VOICE)
    rate = str(spec.get("rate") or "+0%")
    if not re.fullmatch(r"[+-]\d{1,2}%", rate):
        raise ValueError("rate 应写成 +10%、-5% 这样的形式")
    music = None
    if spec.get("music"):
        music = (plan.parent / str(spec["music"])).resolve()
        if not music.is_file():
            raise ValueError(f"配乐文件不存在：{music}")
    audio_mode = spec.get("audio_mode", "original")
    if audio_mode not in ("original", "denoise", "dialogue"):
        raise ValueError("音频处理模式无效")
    source_captions = []
    for cue in spec.get("source_captions", []):
        start = number(cue["start"], "字幕开始", 0)
        end = number(cue["end"], "字幕结束", start)
        source_captions.append((start, end, str(cue["text"])))
    board = {
        "audio_mode": audio_mode, "source_captions": source_captions, "cancelled": cancelled,
        "plan": plan, "width": width, "height": height, "fps": fps, "transition": transition,
        "overlap": overlap, "voice": str(voice) if voice else "", "rate": rate,
        "captions": spec.get("captions", True) is not False, "caption_style": caption_style,
        "music": music, "music_volume": number(spec.get("music_volume", 0.2), "music_volume", 0, 1),
        "title": str(spec.get("title") or plan.stem), "scenes": [],
    }
    images = 0
    for index, raw in enumerate(spec["scenes"], 1):
        if not isinstance(raw, dict):
            raise ValueError(f"镜头 {index} 应为对象")
        board["scenes"].append(scene(board, index, raw, images))
        images += board["scenes"][-1]["kind"] == "image"
    return board


def scene(board, index, raw, images):
    label = f"镜头 {index}"
    unknown = set(raw) - SCENE_KEYS - VISUAL_KEYS - NOTE_KEYS
    if unknown:
        raise ValueError(f"{label}：不认识的字段 {'、'.join(sorted(unknown))}；可用 " + "、".join(sorted(SCENE_KEYS)))
    visual = raw.get("visual") or {}
    if isinstance(visual, str):
        visual = {"image" if Path(visual).suffix.lower() in media_images() else "video": visual}
    if not isinstance(visual, dict):
        raise ValueError(f"{label}：visual 应为对象")
    visual = {**{key: raw[key] for key in VISUAL_KEYS if key in raw}, **visual}  # shorthand on the scene itself
    unknown = set(visual) - VISUAL_KEYS - NOTE_KEYS
    if unknown:
        raise ValueError(f"{label}：visual 里不认识的字段 {'、'.join(sorted(unknown))}；可用 " + "、".join(sorted(VISUAL_KEYS)))
    if sum(bool(visual.get(key)) for key in ("video", "image", "color")) > 1:
        raise ValueError(f"{label}：video、image、color 只能选一个")
    if visual.get("prompt") and not visual.get("image"):
        raise ValueError(f"{label}：写了 prompt 但没有 image 文件名，生图镜头要同时写 image")
    item = {
        "index": index, "narration": re.sub(r"\s+", " ", str(raw.get("narration") or "")).strip(),
        "text": str(raw.get("text") or "").strip(), "text_style": str(raw.get("text_style") or "title"),
        "seconds": number(raw["seconds"], f"{label} seconds", 0.3, 600) if raw.get("seconds") not in (None, "") else None,
        "fit": raw.get("fit") or visual.get("fit"),
    }
    if item["text_style"] not in TEXT_STYLES:
        raise ValueError(f"{label}：text_style 可用 " + "、".join(TEXT_STYLES))
    if item["fit"] is not None and item["fit"] not in FITS:
        raise ValueError(f"{label}：fit 可用 crop、pad、blur")
    base = board["plan"].parent
    if visual.get("video"):
        source = (base / str(visual["video"])).resolve()
        if not source.is_file():
            raise ValueError(f"{label}：视频不存在 {source}")
        info = media.probe(source, board["cancelled"])
        if not info["video"]:
            raise ValueError(f"{label}：{source.name} 没有视频轨")
        start = number(visual.get("in", 0), f"{label} in", 0)
        end = number(visual["out"], f"{label} out", 0) if visual.get("out") not in (None, "") else info["seconds"]
        if not start < end <= info["seconds"] + 0.05:
            raise ValueError(f"{label}：in/out 应在 0–{info['seconds']:.2f}s 内且 in < out")
        speed = number(visual.get("speed", 1), f"{label} speed", 0.25, 4)
        audio = str(visual.get("audio") or "keep")
        if audio not in ("keep", "mute"):
            raise ValueError(f"{label}：audio 可用 keep 或 mute")
        track = visual.get("track", [])
        if not isinstance(track, list) or len(track) > 60:
            raise ValueError(f"{label}：跟踪点最多 60 个")
        item["track"] = [(number(t, "跟踪时间", 0), number(x, "横向位置", 0, 1)) for t, x in track]
        if any(a[0] >= b[0] for a, b in zip(item["track"], item["track"][1:])):
            raise ValueError(f"{label}：跟踪点应按时间递增")
        item.update(kind="video", source=source, src_in=start, src_out=min(end, info["seconds"]), speed=speed,
                    audio=audio if info["audio"] else "mute", info=info,
                    focus=number(visual.get("focus", 0.5), f"{label} focus", 0, 1),
                    focus_y=number(visual.get("focus_y", 0.5), f"{label} focus_y", 0, 1))
    elif visual.get("image"):
        source = (base / str(visual["image"])).resolve()
        if not source.is_file():
            hint = "，先用 image_gen 生成" if visual.get("prompt") else ""
            raise ValueError(f"{label}：图片不存在 {source}{hint}")
        motion = str(visual.get("motion") or "auto")
        if motion == "auto":
            motion = AUTO_MOTION[images % len(AUTO_MOTION)]
        if motion not in MOTIONS:
            raise ValueError(f"{label}：motion 可用 " + "、".join(MOTIONS))
        item.update(kind="image", source=source, motion=motion)
    else:
        item.update(kind="color", color=color(visual.get("color")))
    if item["kind"] != "video" and not item["narration"] and item["seconds"] is None:
        item["seconds"] = 3.0
    return item


def media_images():
    return {".png", ".jpg", ".jpeg", ".webp", ".bmp"}


# ---------------------------------------------------------------- voice-over

def speak(jobs, voice, rate):
    """Synthesise missing narration files in parallel. jobs: [(text, mp3, marks_json)]."""
    pending = [job for job in jobs if not (job[1].is_file() and job[2].is_file())]
    if not pending:
        return
    try:
        import edge_tts
    except ImportError:
        raise ValueError("配音需要 edge-tts。请在插件管理里为 AI 视频创作安装依赖，或去掉 voice 改用无旁白镜头。") from None

    async def one(text, mp3, marks_path, gate):
        async with gate:
            for attempt in range(3):
                marks, temp = [], mp3.with_suffix(".part")
                try:
                    stream = edge_tts.Communicate(text, voice, rate=rate, boundary="SentenceBoundary")
                    with temp.open("wb") as out:
                        async for chunk in stream.stream():
                            if chunk["type"] == "audio":
                                out.write(chunk["data"])
                            elif chunk["type"] == "SentenceBoundary":
                                marks.append({"start": chunk["offset"] / TICKS,
                                              "end": (chunk["offset"] + chunk["duration"]) / TICKS,
                                              "text": chunk["text"]})
                    if temp.stat().st_size < 512:
                        raise ValueError("没有收到音频")
                    temp.replace(mp3)
                    marks_path.write_text(json.dumps(marks, ensure_ascii=False), encoding="utf-8")
                    return
                except Exception as exc:  # network hiccups are common, retry before giving up
                    temp.unlink(missing_ok=True)
                    if attempt == 2:
                        raise ValueError(f"配音失败（音色 {voice}）：{type(exc).__name__} {exc}"[:300]) from None
                    await asyncio.sleep(1.5 * (attempt + 1))

    async def run():
        gate = asyncio.Semaphore(4)
        await asyncio.gather(*(one(*job, gate) for job in pending))

    asyncio.run(run())


def tighten(mp3, marks):
    """edge-tts sentence marks run on through the pause after each sentence, and every file ends
    in about a second of silence. Clip the marks to the voiced audio and return where speech ends,
    so captions keep pace with the voice and scenes don't carry dead air."""
    total = media.probe(mp3)["seconds"] or 0.1
    log = media.run(["ffmpeg", "-hide_banner", "-nostats", "-i", str(mp3), "-af",
                     "silencedetect=n=-40dB:d=0.1", "-f", "null", "-"]).stderr.decode("utf-8", "replace")
    voiced, at, begin = [], 0.0, None
    for kind, value in re.findall(r"silence_(start|end): (-?[\d.]+)", log):
        if kind == "start":
            begin = max(0.0, float(value))
        elif begin is not None:
            if begin > at:
                voiced.append((at, begin))
            at, begin = float(value), None
    end = begin if begin is not None else total
    if end > at:
        voiced.append((at, end))
    if not voiced:
        return marks, total
    tight = []
    for mark in marks:
        inside = [(max(a, mark["start"]), min(b, mark["end"])) for a, b in voiced if b > mark["start"] and a < mark["end"]]
        tight.append({**mark, "start": inside[0][0], "end": inside[-1][1]} if inside else mark)
    return tight, voiced[-1][1]


def voices():
    try:
        import edge_tts
    except ImportError:
        raise ValueError("列出音色需要 edge-tts") from None
    found = asyncio.run(edge_tts.list_voices())
    return [{"voice": v["ShortName"], "gender": v["Gender"], "locale": v["Locale"],
             "style": ", ".join(v.get("VoiceTag", {}).get("VoicePersonalities", []))}
            for v in found if v["Locale"].startswith("zh-")]


# ---------------------------------------------------------------- captions and text

def caption_lines(sentence, limit):
    """Short-video captions: one short line at a time, split at punctuation first."""
    parts = [p for p in re.split(f"(?<=[{re.escape(BREAKS)}])", sentence) if p.strip()]
    lines, current = [], ""
    for part in parts:
        while len(part.strip(STRIP)) > limit:  # hard split very long clauses
            cut = limit
            lines.extend([current] if current else [])
            current = ""
            lines.append(part[:cut])
            part = part[cut:]
        if current and len((current + part).strip(STRIP)) > limit:
            lines.append(current)
            current = part
        else:
            current += part
    if current:
        lines.append(current)
    cleaned = [line.strip().rstrip(STRIP).lstrip(STRIP) for line in lines]
    return [line for line in cleaned if line]


def timed_captions(marks, narration, spoken, limit):
    """Spread each sentence's time over its lines by character count."""
    if not marks:
        marks = [{"start": 0.05, "end": spoken, "text": narration}]
    cues = []
    for mark in marks:
        lines = caption_lines(mark["text"], limit)
        weights = [max(1, len(line)) for line in lines]
        total, at = sum(weights), mark["start"]
        span = max(0.2, mark["end"] - mark["start"])
        for line, weight in zip(lines, weights):
            length = span * weight / total
            cues.append((at, at + length, line))
            at += length
    return cues


def ass_time(value):
    centis = max(0, round(value * 100))
    hours, rest = divmod(centis, 360000)
    minutes, rest = divmod(rest, 6000)
    return f"{hours}:{minutes:02d}:{rest // 100:02d}.{rest % 100:02d}"


def ass_text(value):
    value = value.replace("\\", "＼").replace("{", "｛").replace("}", "｝")
    return value.replace("\r", "").replace("\n", r"\N")


def ass_styles(width, height, caption_style):
    unit = min(width, height) / 1080
    portrait = height > width
    bottom = round(height * (0.22 if portrait else 0.08))

    def style(name, size, primary, outline, align, margin_v, *, bold=-1, back="&H00000000", border=1,
              shadow=0, margin_h=60, edge="&H00000000"):
        return (f"Style: {name},Microsoft YaHei,{round(size * unit)},{primary},&H000000FF,{edge},{back},"
                f"{bold},0,0,0,100,100,0,0,{border},{round(outline * unit, 1)},{round(shadow * unit, 1)},{align},"
                f"{round(margin_h * unit)},{round(margin_h * unit)},{margin_v},1")

    captions = {
        "bold": style("Caption", 66 if portrait else 58, "&H00FFFFFF", 4.5, 2, bottom),
        "clean": style("Caption", 60 if portrait else 52, "&H00FFFFFF", 2, 2, bottom, bold=0, shadow=2,
                       back="&H64000000"),
        "variety": style("Caption", 70 if portrait else 60, "&H0000E6FF", 5, 2, bottom),
    }
    return "\n".join([
        captions[caption_style],
        style("title", 112 if portrait else 96, "&H0000DCFF", 6, 8, round(height * (0.14 if portrait else 0.1))),
        style("subtitle", 80 if portrait else 70, "&H00FFFFFF", 5, 8, round(height * (0.14 if portrait else 0.1))),
        style("big", 132 if portrait else 120, "&H00FFFFFF", 7, 5, 0),
        # BorderStyle 3 draws an opaque box in the outline colour; the outline width pads it.
        style("lower", 58, "&H00FFFFFF", 16, 1, round(height * (0.3 if portrait else 0.16)), border=3,
              edge="&H50000000", margin_h=70),
    ])


def subtitles_file(path, board, events):
    width, height = board["width"], board["height"]
    head = ["[Script Info]", "ScriptType: v4.00+", f"PlayResX: {width}", f"PlayResY: {height}",
            "WrapStyle: 0", "ScaledBorderAndShadow: yes", "", "[V4+ Styles]",
            "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, "
            "Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, "
            "Alignment, MarginL, MarginR, MarginV, Encoding",
            ass_styles(width, height, board["caption_style"]), "", "[Events]",
            "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text"]
    lines = [f"Dialogue: {layer},{ass_time(start)},{ass_time(end)},{style},,0,0,0,,{prefix}{ass_text(text)}"
             for layer, start, end, style, prefix, text in events]
    path.write_text("\n".join(head + lines) + "\n", encoding="utf-8-sig")


# ---------------------------------------------------------------- scenes

def even(value):
    return max(2, int(value) // 2 * 2)


def default_fit(item, width, height):
    if item["kind"] != "video" or not item["info"].get("width"):
        return "crop"
    source = item["info"]["width"] / item["info"]["height"]
    return "crop" if abs(math.log(source / (width / height))) < math.log(1.25) else "blur"


def canvas(fit, width, height, focus=0.5, focus_y=0.5, *, src="[0:v]", out="[canvas]", track=None):
    """Fill a width x height frame from any aspect ratio."""
    # A sum of clamped ramps interpolates the subject's position without a jump at shot boundaries.
    position = f"{focus:.4f}"
    if track:
        position = str(track[0][1])
        for (t0, x0), (t1, x1) in zip(track, track[1:]):
            if x0 != x1:
                position += f"+({x1-x0:.5f})*clip((t-{t0})/{t1-t0:.6f},0,1)"
    cover = (f"scale={width}:{height}:force_original_aspect_ratio=increase:flags=lanczos,"
             f"crop={width}:{height}:'(iw-{width})*({position})':(ih-{height})*{focus_y:.4f}")
    contain = f"scale={width}:{height}:force_original_aspect_ratio=decrease:flags=lanczos"
    if fit == "crop":
        return [f"{src}{cover}{out}"]
    if fit == "pad":
        return [f"{src}{contain},pad={width}:{height}:(ow-iw)/2:(oh-ih)/2:color=black{out}"]
    small_w, small_h = even(width / 4), even(height / 4)
    return [f"{src}split=2[bgsrc][fgsrc]",
            f"[bgsrc]scale={small_w}:{small_h}:force_original_aspect_ratio=increase,crop={small_w}:{small_h},"
            f"gblur=sigma=6,eq=brightness=-0.07:saturation=1.15,scale={width}:{height}[bg]",
            f"[fgsrc]{contain}[fg]",
            f"[bg][fg]overlay=(W-w)/2:(H-h)/2{out}"]


def zoom(motion, frames):
    last = max(1, frames - 1)
    center_x, center_y = "(iw-iw/zoom)/2", "(ih-ih/zoom)/2"
    return {
        "in": (f"1+0.1*on/{last}", center_x, center_y),
        "out": (f"1.1-0.1*on/{last}", center_x, center_y),
        "right": ("1.1", f"(iw-iw/zoom)*on/{last}", center_y),
        "left": ("1.1", f"(iw-iw/zoom)*(1-on/{last})", center_y),
        "down": ("1.1", center_x, f"(ih-ih/zoom)*on/{last}"),
        "up": ("1.1", center_x, f"(ih-ih/zoom)*(1-on/{last})"),
        "none": ("1", "0", "0"),
    }[motion]


def tempo(speed):
    steps = []
    while speed > 2:
        steps.append("atempo=2")
        speed /= 2
    while speed < 0.5:
        steps.append("atempo=0.5")
        speed /= 0.5
    if abs(speed - 1) > 1e-3:
        steps.append(f"atempo={speed:.4f}")
    return steps


def render_scene(item, board, target):
    width, height, fps = board["width"], board["height"], board["fps"]
    length = item["render_seconds"]
    frames = item["frames"]
    fit = item["fit"] or default_fit(item, width, height)
    command = ["ffmpeg", "-nostdin", "-v", "error", "-y"]
    graph = []
    if item["kind"] == "video":
        span = item["src_out"] - item["src_in"]
        command += ["-ss", f"{item['src_in']:.3f}", "-t", f"{span:.3f}", "-i", str(item["source"])]
        hold = max(0.0, length - span / item["speed"]) + 2 / fps
        graph += canvas(fit, width, height, item["focus"], item["focus_y"], track=item["track"],
                        src=f"[0:V:0]setpts=(PTS-STARTPTS)/{item['speed']:.4f},fps={fps},")
        graph.append(f"[canvas]setsar=1,tpad=stop_mode=clone:stop_duration={hold:.3f},"
                     f"trim=end_frame={frames},format=yuv420p[v]")
    elif item["kind"] == "image":
        command += ["-framerate", str(fps), "-i", str(item["source"])]
        z, x, y = zoom(item["motion"], frames)
        graph += canvas(fit, width * 2, height * 2, src="[0:v]")
        graph.append(f"[canvas]zoompan=z='{z}':x='{x}':y='{y}':d={frames}:s={width}x{height}:fps={fps},"
                     f"trim=end_frame={frames},setsar=1,format=yuv420p[v]")
    else:
        top, bottom = item["color"], shade(item["color"], 0.45)
        command += ["-f", "lavfi", "-i", f"gradients=s={width}x{height}:c0=0x{top}:c1=0x{bottom}:x0=0:y0=0:"
                                         f"x1={width}:y1={height}:speed=0.006:r={fps}:d={length + 1:.3f}"]
        graph.append(f"[0:v]trim=end_frame={frames},setsar=1,format=yuv420p[v]")
    sounds = []
    if item.get("voice_file"):
        command += ["-i", str(item["voice_file"])]
        delay = round(item["lead"] * 1000)
        sounds.append(f"[1:a]aresample=48000,aformat=channel_layouts=stereo,adelay={delay}:all=1[nar]")
    if item["kind"] == "video" and item["audio"] == "keep":
        level = 0.3 if item.get("voice_file") else 1.0
        filters = ["asetpts=PTS-STARTPTS", *tempo(item["speed"]), "aresample=48000", "aformat=channel_layouts=stereo"]
        if board["audio_mode"] != "original":
            filters.extend(["highpass=f=85", "afftdn=nr=12:nf=-35:tn=1"])
        if board["audio_mode"] == "dialogue":
            filters.extend(["dialoguenhance=enhance=2", "pan=stereo|c0=0.22*FL+0.78*FC|c1=0.22*FR+0.78*FC"])
        chain = ",".join([*filters, f"volume={level}"])
        sounds.append(f"[0:a:0]{chain}[src]")
    labels = "".join(label for label in ("[nar]", "[src]") if any(s.endswith(label) for s in sounds))
    if len(sounds) == 2:
        graph += sounds + [f"{labels}amix=inputs=2:duration=longest:normalize=0[mixed]"]
        last = "[mixed]"
    elif sounds:
        graph += sounds
        last = labels
    else:
        graph.append("anullsrc=r=48000:cl=stereo[silence]")
        last = "[silence]"
    # Limit each stream independently. An output frame limit can stop FFmpeg before the last audio packet.
    graph.append(f"{last}apad,atrim=end_sample={round(length * 48000)},asetpts=N/SR/TB[a]")
    temp = target.with_name(target.stem + ".part.mkv")
    command += ["-filter_complex", ";".join(graph), "-map", "[v]", "-map", "[a]",
                "-r", str(fps), *ENCODE, str(temp)]
    try:
        media.run(command, timeout=900, cancelled=board["cancelled"])
    except Exception as exc:
        temp.unlink(missing_ok=True)
        raise ValueError(f"镜头 {item['index']} 渲染失败：{exc}"[:1500]) from None
    temp.replace(target)


# ---------------------------------------------------------------- whole film

def plan_timeline(board, cache):
    """Fix every scene's duration from its narration and footage, then its place on the timeline."""
    overlap, warnings = board["overlap"], []
    jobs = []
    for item in board["scenes"]:
        if item["narration"] and board["voice"]:
            key = digest({"text": item["narration"], "voice": board["voice"], "rate": board["rate"]})
            item["voice_file"], item["marks_file"] = cache / f"voice-{key}.mp3", cache / f"voice-{key}.json"
            jobs.append((item["narration"], item["voice_file"], item["marks_file"]))
        elif item["narration"]:
            warnings.append(f"镜头 {item['index']}：voice 为空，旁白只作字幕显示")
    speak(jobs, board["voice"], board["rate"])
    start, count = 0.0, len(board["scenes"])
    for position, item in enumerate(board["scenes"]):
        item["lead"] = overlap + 0.05 if position and overlap else 0.12
        needed = 0.0
        if item.get("voice_file"):
            data = json.loads(item["marks_file"].read_text(encoding="utf-8"))
            if isinstance(data, list):  # fresh from edge-tts: clip the marks to the voiced audio once
                marks, end = tighten(item["voice_file"], data)
                data = {"marks": marks, "speech_end": end}
                item["marks_file"].write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
            item["marks"], item["spoken"] = data["marks"], max(0.1, data["speech_end"])
            needed = item["lead"] + item["spoken"] + 0.3
        elif item["narration"]:  # captions only: give readers ~5 characters per second
            item["spoken"] = max(1.2, len(item["narration"]) / 5)
            item["marks"] = []
            needed = item["lead"] + item["spoken"] + 0.25
        if item["kind"] == "video":
            played = (item["src_out"] - item["src_in"]) / item["speed"]
            visible = item["seconds"] or max(played, needed)
            if visible + 0.05 < needed:
                warnings.append(f"镜头 {item['index']}：旁白需要 {needed:.1f}s，已从 {visible:.1f}s 延长")
                visible = needed
            if visible > played + 0.05:
                warnings.append(f"镜头 {item['index']}：素材只有 {played:.1f}s，末帧定格 {visible - played:.1f}s")
        else:
            visible = max(item["seconds"] or 0, needed)
            if item["seconds"] and item["seconds"] + 0.05 < needed:
                warnings.append(f"镜头 {item['index']}：旁白需要 {needed:.1f}s，已从 {item['seconds']:.1f}s 延长")
        item["start"] = start
        item["visible"] = visible
        item["render_seconds"] = visible + (overlap if position < count - 1 else 0)
        # Round absolute cut points so a fraction of a frame cannot accumulate at every join.
        end_frame = round((start + item["render_seconds"]) * board["fps"])
        item["frames"] = max(1, end_frame - round(start * board["fps"]))
        start += visible
    if overlap and any(item["visible"] < overlap * 2 for item in board["scenes"]):
        warnings.append("有镜头短于两倍转场时长，转场会显得仓促")
    return start, warnings


def scene_key(item, board):
    source = item.get("source")
    stat = source.stat() if source else None
    fields = {key: item.get(key) for key in ("kind", "src_in", "src_out", "speed", "audio", "focus", "focus_y",
                                             "motion", "color", "fit", "track", "render_seconds", "frames", "lead")}
    fields["audio_mode"] = board["audio_mode"]
    return digest({"v": VERSION, **fields, "source": str(source or ""), "mtime": stat and stat.st_mtime_ns,
                   "bytes": stat and stat.st_size, "voice": str(item.get("voice_file") or ""),
                   "frame": [board["width"], board["height"], board["fps"]]})


def text_events(board):
    width, height = board["width"], board["height"]
    limit = 14 if height > width * 1.2 else 22 if width > height * 1.2 else 16
    events = [(1, start, end, "Caption", "", text) for start, end, text in board["source_captions"]]
    for position, item in enumerate(board["scenes"]):
        begin, end = item["start"], item["start"] + item["visible"]
        if item["text"]:
            show = begin + (0.15 if position == 0 else board["overlap"] * 0.6)
            events.append((2, show, end - 0.05, item["text_style"], r"{\fad(180,150)}", item["text"]))
        if board["captions"] and item["narration"]:
            offset = begin + item["lead"]
            cues = timed_captions(item["marks"], item["narration"], item["spoken"], limit)
            for number_, (cue_start, cue_end, line) in enumerate(cues):
                stop = cues[number_ + 1][0] if number_ + 1 < len(cues) else cue_end + 0.25
                events.append((1, offset + cue_start, min(offset + stop, end), "Caption", "", line))
    return events


def assemble(board, segments, total, work, target):
    count, overlap = len(segments), board["overlap"]
    command = ["ffmpeg", "-nostdin", "-v", "error", "-y"]
    for segment in segments:
        command += ["-i", str(segment)]
    graph = []
    if count == 1:
        video, audio = "[0:v]", "[0:a]"
    elif overlap:
        video, audio = "[0:v]", "[0:a]"
        for index in range(1, count):
            offset = board["scenes"][index]["start"]
            graph.append(f"{video}[{index}:v]xfade=transition={board['transition']}:duration={overlap:.3f}:"
                         f"offset={offset:.3f}[vx{index}]")
            graph.append(f"{audio}[{index}:a]acrossfade=d={overlap:.3f}:c1=tri:c2=tri[ax{index}]")
            video, audio = f"[vx{index}]", f"[ax{index}]"
    else:
        # Joint concat pads the shorter stream at every cut. Keep speech on its sample timeline.
        videos = "".join(f"[{index}:v]" for index in range(count))
        audios = "".join(f"[{index}:a]" for index in range(count))
        graph.append(f"{videos}concat=n={count}:v=1:a=0,settb=1/{board['fps']},setpts=N[vcat]")
        graph.append(f"{audios}concat=n={count}:v=0:a=1,asetpts=N/SR/TB[acat]")
        video, audio = "[vcat]", "[acat]"
    events = text_events(board)
    if events:
        subtitles_file(work / "text.ass", board, events)
        graph.append(f"{video}ass=text.ass[vtext]")
        video = "[vtext]"
    # Some FFmpeg versions emit non-finite samples for short, silent inputs. Keep silence at zero.
    loud = ("loudnorm=I=-14:TP=-1.5:LRA=11,aresample=48000,"
            "aeval=exprs='if(isnan(val(ch))+isinf(val(ch)),0,val(ch))':c=same")
    if board["music"]:
        command += ["-stream_loop", "-1", "-i", str(board["music"])]
        fade = max(0.0, total - 2)
        graph += [f"[{count}:a:0]aresample=48000,aformat=channel_layouts=stereo,volume={board['music_volume']:.3f},"
                  f"atrim=duration={total:.3f},afade=t=in:d=0.8,afade=t=out:st={fade:.3f}:d=2[bgm]",
                  f"{audio}asplit=2[voice][key]",
                  "[bgm][key]sidechaincompress=threshold=0.02:ratio=6:attack=15:release=350[ducked]",
                  f"[voice][ducked]amix=inputs=2:duration=first:normalize=0,{loud}[aout]"]
    else:
        graph.append(f"{audio}{loud}[aout]")
    if count == 1 and not events:
        video = "0:v:0"  # No video filter output to map for a single uncaptioned shot.
    command += ["-filter_complex", ";".join(graph), "-map", video, "-map", "[aout]",
                "-c:v", "libx264", "-preset", "fast", "-crf", "20", "-pix_fmt", "yuv420p", "-r", str(board["fps"]),
                "-c:a", "aac", "-b:a", "192k", "-t", f"{total:.3f}", "-movflags", "+faststart", str(target)]
    media.run(command, cwd=work, timeout=3600, cancelled=board["cancelled"])
    return len(events)


def next_version(target):
    match = re.fullmatch(r"(.*)_v(\d+)", target.stem)
    stem, number_ = (match[1], int(match[2]) + 1) if match else (target.stem, 2)
    while (candidate := target.with_name(f"{stem}_v{number_}{target.suffix}")).exists():
        number_ += 1
    return candidate


def build(plan_path, output, cancelled=None):
    began = time.monotonic()
    target = Path(output).resolve()
    if target.suffix.lower() != ".mp4":
        raise ValueError("成片请用 .mp4 文件名")
    if target.exists():
        raise ValueError(f"{target.name} 已存在，已有文件会保留。请另存为 {next_version(target).name}")
    board = load(plan_path, cancelled)
    cache = board["plan"].parent / ".build"
    cache.mkdir(exist_ok=True)
    total, warnings = plan_timeline(board, cache)
    jobs, reused = [], 0
    for item in board["scenes"]:
        segment = cache / f"scene-{scene_key(item, board)}.mkv"
        item["segment"] = segment
        if segment.is_file():
            reused += 1
        else:
            if not any(job["segment"] == segment for job in jobs):
                jobs.append(item)
    with ThreadPoolExecutor(max_workers=max(1, min(3, (os.cpu_count() or 2) // 2))) as pool:
        list(pool.map(lambda item: render_scene(item, board, item["segment"]), jobs))
    target.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=target.parent, prefix=".build-") as temp:
        work = Path(temp)
        result = work / "film.mp4"
        cues = assemble(board, [item["segment"] for item in board["scenes"]], total, work, result)
        info = media.probe(result, cancelled)
        if abs(info["seconds"] - total) > max(0.2, 2 / board["fps"]):
            raise ValueError(f"成片时长 {info['seconds']:.2f}s 与时间轴 {total:.2f}s 不符")
        media.publish(result, target)
    cover = target.with_name(target.stem + "_封面.jpg")
    if not cover.exists():
        cover.write_bytes(media.frame(target, min(1.0, total / 2), width=max(board["width"], board["height"])))
    scenes = [{"scene": item["index"], "start": round(item["start"], 2), "end": round(item["start"] + item["visible"], 2),
               "visual": item["kind"], **({"narration_seconds": round(item["spoken"], 2)} if item.get("spoken") else {})}
              for item in board["scenes"]]
    return {"file": str(target), "cover": str(cover), "seconds": round(info["seconds"], 3),
            "size": f"{info['width']}x{info['height']}", "fps": board["fps"], "audio": info["audio"],
            "scenes": scenes, "captions": cues, "rendered_scenes": len(jobs), "cached_scenes": reused,
            "warnings": warnings, "elapsed_seconds": round(time.monotonic() - began, 1)}
