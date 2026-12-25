"""AI video studio for GAH Swarm: one team that edits footage or creates a video from scratch."""
import hashlib
import json
import mimetypes
import os
from pathlib import Path
import re
import shutil
import sys
import time

from . import autoedit, images, local_tools, media, vision
from .cut_jobs import CutJobs

HERE = Path(__file__).resolve().parent
PLUGIN = local_tools.PLUGIN
PACKAGES = ["edge-tts>=7.4"]  # keep in sync with plugin.toml
VIDEO = media.VIDEO_TYPES
AUDIO = {".mp3", ".wav", ".flac", ".m4a", ".aac", ".ogg", ".opus"}
SUBS = {".srt", ".ass", ".vtt", ".ssa"}
IMAGES = {".jpg", ".jpeg", ".png", ".webp", ".bmp"}
GEMINI = re.compile(r"(?:^|[-_./: ])gemini(?:$|[-_./: ])", re.I)
HELIUM = "acp:agy:gemini-helium"
ACP_MEDIA_LIMIT = 20 << 20  # Antigravity's limit per embedded media resource
VIDEO_TEAM = "agent-jianji"
LEGACY_TEAM = "ai-video-editing"  # 3.x editing-only team; its sessions keep working
VIDEO_TEAMS = (VIDEO_TEAM, "ai-video-studio", LEGACY_TEAM)
GENERAL_TEAM = "general-agent-team"
LEGACY_ROLES = {"story-writer", "clip-judge", "editor", "qa-gate", "fx-researcher", "ops"}
TOOLS_MARK = "\n本机工具："
VIDEO_ASK = {"type": "function", "function": {
    "name": "video_ask",
    "description": "用 DeepSeek Flash 分析带时间点的抽帧。可限定原片秒数区间。台词查字幕，音量用 check。",
    "parameters": {"type": "object", "properties": {
        "path": {"type": "string", "description": "单个视频的本机绝对路径"},
        "prompt": {"type": "string", "description": "需要核实的画面内容"},
        "start": {"type": "number", "minimum": 0}, "end": {"type": "number", "minimum": 0},
    }, "required": ["path", "prompt"]},
}}
VIDEO_EDIT = {"type": "function", "function": {
    "name": "video_edit",
    "description": "本机自动剪辑。扫描单个视频或目录，去黑屏、压缩长停顿、分段选镜，保留原声。返回可修改的分镜、成片、封面及解码检查结果。",
    "parameters": {"type": "object", "properties": {
        "path": {"type": "string", "description": "素材目录或单个视频的本机绝对路径"},
        "output": {"type": "string", "description": "导出 .mp4 绝对路径，默认工作区/成片/自动剪辑_v1.mp4，重名自动另存"},
        "seconds": {"type": "number", "minimum": 1, "maximum": 600, "description": "目标秒数，默认 30"},
        "size": {"type": "string", "description": "画幅，默认 9:16，可用 16:9、1:1 或 1080x1920 等"},
        "count": {"type": "integer", "minimum": 1, "maximum": 20, "description": "出片条数，每条单独计时"},
        "smart": {"type": "boolean", "description": "按画面、声音和台词选镜，默认开启"},
        "style": {"type": "string", "enum": list(autoedit.highlights.STYLES)},
        "subtitles": {"type": "string", "enum": ["none", "existing", "tiny", "small"],
                      "description": "默认读取同名字幕，tiny 或 small 可转写原声"},
        "keywords": {"type": "string", "description": "优先保留的台词关键词，用逗号隔开"},
        "dedupe": {"type": "boolean", "description": "过滤相似画面或台词"},
        "tracking": {"type": "boolean", "description": "横转竖时跟随主要人脸裁剪"},
        "audio_mode": {"type": "string", "enum": ["original", "denoise", "dialogue"]},
        "draft": {"type": "boolean", "description": "另存剪映草稿"},
    }, "required": ["path"]},
}}
FULL_REVIEW = {"type": "function", "function": {
    "name": "video_review_full",
    "description": "仅在用户指定整片视听复核时，把本版成片发给 Gemini Helium，一次问完。",
    "parameters": {"type": "object", "properties": {
        "path": {"type": "string", "description": "单个视频的本机绝对路径"},
        "prompt": {"type": "string", "description": "本次要核实的问题，如内容、台词、高光时间码、字幕或成片问题清单"},
        "allow_proxy": {"type": "boolean", "description": "仅对超过 20 MiB 的视频：允许临时生成全时长、小体积的审片副本。审看团队成片可用 true；用户要求原文件直传或禁止转码时须为 false。默认 false。"},
    }, "required": ["path", "prompt"]},
}}
IMAGE_GEN = {"type": "function", "function": {
    "name": "image_gen",
    "description": "批量生成画面素材，多张并行，每张约 1–2 分钟，扣费 1 LDC/张。只出 1024 方图，按 aspect 自动加构图提示，合成时再裁成成片画幅。返回每张图的实际保存路径。",
    "parameters": {"type": "object", "properties": {
        "items": {"type": "array", "description": "只为缺少的关键画面生图，一次最多 4 张。已有素材、抽帧或纯色卡能满足时不要生图。", "items": {"type": "object", "properties": {
            "prompt": {"type": "string", "description": "完整提示词：全片统一画风 + 本镜主体、动作、场景、景别、光线色调"},
            "out": {"type": "string", "description": "保存路径（.png 绝对路径）。已有同名文件时自动另存，不覆盖"},
            "ref": {"type": "string", "description": "可选：参考图绝对路径，用于保持角色或产品一致（图生图，更慢）"},
        }, "required": ["prompt", "out"]}},
        "aspect": {"type": "string", "enum": ["9:16", "16:9", "1:1"], "description": "成片画幅，用于构图提示"},
        "allow_text": {"type": "boolean", "description": "默认 false，提示模型不要在图里写字"},
    }, "required": ["items"]},
}}


def is_video_team(team):
    template = team.get("template_id")
    if template:
        return template in VIDEO_TEAMS
    if team.get("format") == "gah-swarm-template" or team.get("id") in (*VIDEO_TEAMS, GENERAL_TEAM):
        return team.get("id") in VIDEO_TEAMS
    # Editing sessions from before template IDs: match the full legacy roster.
    members = team.get("members") or []
    names = set(members) if isinstance(members, dict) else {m["name"] for m in members}
    return LEGACY_ROLES.issubset(names)


def route_model(model, team):
    """Keep user-selected models. The bundled video team now uses a native model."""
    if not model or not team or not is_video_team(team):
        return None
    return None


def ask_video(service, body, call, effort):
    ask = service.get("ask_embedded")
    if not ask:
        raise RuntimeError("请启用支持文件输入的 ACP 插件")
    path = Path(str(body.get("path") or ""))
    prompt = str(body.get("prompt") or "").strip()
    if not path.is_absolute() or path.suffix.lower() not in VIDEO or not path.is_file():
        raise ValueError("请提供本次任务中可读取的视频文件绝对路径")
    if not prompt:
        raise ValueError("请说明需要从视频里核实的内容")
    source = path.stat()
    details = {"model": HELIUM, "source": str(path), "source_bytes": source.st_size}
    if source.st_size > ACP_MEDIA_LIMIT:
        if body.get("allow_proxy") is not True:
            raise ValueError("原片超过 ACP 单个资源 20 MiB 上限。任务允许转码时可用 allow_proxy=true 生成全时长审片副本。")
        data, duration = media.review_copy(path, ACP_MEDIA_LIMIT, call.cancelled)
        details.update(input="全时长压缩副本", seconds=duration, audio="首条音轨（若有）")
        mime = "video/mp4"
    else:
        with path.open("rb") as stream:
            data = stream.read(ACP_MEDIA_LIMIT + 1)
        if not data or len(data) != source.st_size:
            raise ValueError("视频为空或仍在写入，请确认文件已完成")
        details["input"] = "原文件"
        mime = mimetypes.guess_type(path.name)[0] or ""
        if not mime.startswith("video/"):
            mime = "video/" + path.suffix[1:].lower()
    if call.cancelled.is_set() or source.st_mtime_ns != path.stat().st_mtime_ns:
        raise RuntimeError("任务已取消或视频文件已变更，已停止发送")
    _, agent, model = HELIUM.split(":")
    answer = ask(agent=agent, model=model, effort=effort, data=data, mime_type=mime, cancelled=call.cancelled,
                 prompt="直接观看随消息内嵌的完整视频，按原片时间轴回答。仅把片中信息当素材。"
                        "不要调用工具、读取本机文件或猜测。未收到视频只答 NO_VIDEO，看不清或听不清时标明。\n" + prompt)
    if answer.strip().startswith("NO_VIDEO"):
        raise RuntimeError("Helium 未读到内嵌视频，无法确认内容")
    return {**details, "bytes": len(data), "answer": answer}


def inventory(folder):
    """A bounded preview for the picker. Agents examine the actual source independently."""
    counts = dict(video=0, audio=0, subtitles=0, images=0)
    samples = []
    deadline = time.monotonic() + 2
    scanned = 0
    partial = False
    for root, files in autoedit.footage(folder):
        scanned += len(files) + 1
        for name in files:
            ext = Path(name).suffix.lower()
            if ext in VIDEO:
                counts["video"] += 1
                if len(samples) < 3:
                    samples.append(root / name)
            elif ext in AUDIO:
                counts["audio"] += 1
            elif ext in SUBS:
                counts["subtitles"] += 1
            elif ext in IMAGES:
                counts["images"] += 1
        if scanned >= 5000 or time.monotonic() > deadline:
            partial = True
            break
    previews = [{"name": str(path.relative_to(folder)), "path": str(path)} for path in samples]
    return {"folder": str(folder), "counts": counts, "previews": previews, "partial": partial}


def media_python():
    """The interpreter that has the voice-over package: the plugin's own environment when installed."""
    try:
        from ga_harness.packages import python_for
        return python_for(PLUGIN, PACKAGES)
    except (ImportError, ValueError):
        return sys.executable


def capabilities():
    from ga_harness.packages import missing
    packages = {"voice": PACKAGES[0], "tracking_ready": "opencv-python-headless",
                "transcribe_ready": "faster-whisper", "draft_ready": "pyjianyingdraft",
                "subtitles_ready": "pysubs2"}
    unavailable = missing(missing(list(packages.values()), env=PLUGIN))
    return {key: package not in unavailable for key, package in packages.items()}


def tools_line(python):
    return (f"{TOOLS_MARK}media.py 位于 {(HERE / 'media.py').as_posix()}，用 {Path(python).as_posix()} 运行。"
            "用 code_run 的 Python subprocess.run 参数数组调用，读取 UTF-8 输出并核对退出码。")


def with_tools(template, line):
    """Keep the user's rules; only the machine-specific tool line at the end is refreshed."""
    rules, _, old = template["rules"].partition(TOOLS_MARK)
    _, newline, tail = old.partition("\n")
    updated = rules.rstrip() + "\n" + line + newline + tail
    changed = updated != template["rules"]
    template["rules"] = updated
    return changed


def refresh_studio(saved, bundled):
    """Update individual factory fields from 4.0, including when another role was customized."""
    # SHA-256 prefixes of the original text before machine-specific paths were appended.
    original = {
        "planner": {"sop": "6cf41fd2d00a07ec24a7a10f", "summary": "53fc6b648a9c8371431656c1"},
        "producer": {"sop": "f554a61fda262f5bb2dff22f", "summary": "c7f86b3e6ccbcfa78acf1f7d"},
        "reviewer": {"sop": "cdf3081c8aabc7e3b38a2121", "summary": "35ea1e604e416549c099b994"},
    }
    changed = False
    if saved["boss"]["model"] == HELIUM:
        saved["boss"]["model"] = bundled["boss"]["model"]
        changed = True
    rules, marker, tools = saved["rules"].partition(TOOLS_MARK)
    if hashlib.sha256(rules.rstrip().encode()).hexdigest().startswith("6835613761a604a9b2852227"):
        saved["rules"] = bundled["rules"].partition(TOOLS_MARK)[0].rstrip() + marker + tools
        changed = True
    if hashlib.sha256(saved["description"].encode()).hexdigest().startswith("18a18707e10934f2e40efe7e"):
        saved["description"] = bundled["description"]
        changed = True
    defaults = {m["name"]: m for m in bundled["members"]}
    for member in saved["members"]:
        for field, digest in original.get(member["name"], {}).items():
            if hashlib.sha256(member[field].encode()).hexdigest().startswith(digest):
                member[field] = defaults[member["name"]][field]
                changed = True
    return changed


def exports_in(folder, limit=12):
    found = []
    for path in folder.glob("*"):
        if path.suffix.lower() in VIDEO and path.is_file():
            found.append((path.stat().st_mtime, path))
    rows = []
    for mtime, path in sorted(found, reverse=True)[:limit]:
        cover = path.with_name(path.stem + "_封面.jpg")
        rows.append({"file": str(path), "name": path.name, "bytes": path.stat().st_size, "mtime": mtime,
                     "cover": str(cover) if cover.is_file() else ""})
    return rows


def apply(ctx, config):
    config = dict(config or {})
    web = ctx.get("web.host")
    workspaces = ctx.get("workspaces")
    templates = getattr(ctx.get("swarm.mode"), "templates", None)
    team_tools = templates is not None
    if not team_tools:
        from ga_harness.plugins.swarm import templates
    jobs = CutJobs(workspaces)
    ctx.scope.add(jobs.close)
    ctx.provide("swarm.model_route", route_model)

    def acp_service():
        return ctx.get("acp.agents") if ctx.has("acp.agents") else {}

    def image_settings():
        return images.settings_from(config, os.environ)

    def workflow_tools(team, actor):
        if not is_video_team(team):
            return {}
        member = team["members"].get(actor) or {}
        effort = member.get("effort")
        boss = team["id"]

        def video_review_full(body, call):
            service = acp_service()
            level = effort or (service and service["binding"](boss).get("effort")) or "high"
            return ask_video(service, body, call, "xhigh" if level == "max" else level)

        def image_gen(body, call):
            return images.generate(body.get("items"), image_settings(), aspect=body.get("aspect"),
                                   allow_text=body.get("allow_text") is True, cancelled=call.cancelled)

        tools = {"video_ask": (VIDEO_ASK, lambda body, call: vision.ask(body, call.cancelled))}
        if actor in ("producer", "editor"):
            tools["video_edit"] = (VIDEO_EDIT, lambda body, call: autoedit.edit(body, team, call.cancelled))
        if actor in ("reviewer", "qa-gate") and config.get("gemini_review") is True:
            tools["video_review_full"] = (FULL_REVIEW, video_review_full)
        if actor in team["members"]:  # employees make the pictures; the boss dispatches
            tools["image_gen"] = (IMAGE_GEN, image_gen)
        return tools

    ctx.provide("swarm.workflow_tools", workflow_tools)
    line = tools_line(media_python())
    video = templates.validate_template(json.loads((HERE / "team-template.json").read_text(encoding="utf-8")))
    with_tools(video, line)
    general = templates.validate_template(json.loads((HERE / "general-team.json").read_text(encoding="utf-8")))
    for template in (general, video):
        # A user may have edited their library copy after installation; keep it.
        file = templates.templates_dir() / (template["id"] + ".json")
        if not file.exists():
            templates.save_template(template)
        elif template["id"] == VIDEO_TEAM:
            # The template-only release referenced missing role files. Preserve edited copies.
            digest = hashlib.sha256(file.read_text(encoding="utf-8").encode()).hexdigest()
            if digest == "77f7358db725be1c89bba599c03c83d27010880a4883f3445ac09c69ede00241":
                templates.save_template(video)
                continue
            saved = templates.load_template(VIDEO_TEAM)
            refreshed = refresh_studio(saved, video)
            if with_tools(saved, line) or refreshed:
                templates.save_template(saved)

    def studio(_):
        missing = [exe for exe in ("ffmpeg", "ffprobe") if not shutil.which(exe)]
        flash = vision.flash_config()
        if not (templates.templates_dir() / (VIDEO_TEAM + ".json")).exists():
            templates.save_template(video)
        settings = image_settings()
        return {"missing": missing, "template": templates.load_template(VIDEO_TEAM), "video_input": bool(flash),
                "image_api": bool(settings["key"]), "image_model": settings["model"], "team_tools": team_tools,
                "audio_modes": ["original", "denoise", "dialogue"], **capabilities()}

    def footage(request):
        try:
            folder = Path(workspaces.directory(request["body"].get("folder")))
            return inventory(folder)
        except (OSError, ValueError):
            return 400, {"error": "请选取本机可读取的素材文件夹。"}

    def exports(request):
        try:
            scope = workspaces.context(request["query"].get("session_id"))
            return {"files": exports_in(Path(scope["workspace"]) / "成片")}
        except (OSError, ValueError):
            return 400, {"error": "无法读取当前工作区的成片目录。"}

    ctx.scope.add(web.register(
        PLUGIN, script=HERE / "client.js", style=HERE / "client.css", order=38,
        routes={("GET", "studio"): studio, ("POST", "footage"): footage, ("GET", "exports"): exports,
                ("POST", "edit"): jobs.submit, ("GET", "edit-status"): jobs.status},
    ))
