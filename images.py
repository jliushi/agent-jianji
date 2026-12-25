"""Image generation through an OpenAI-compatible images API (default: l0veyou).

Requests run in parallel. A finished image is written next to the requested path and never
replaces an existing file. The API key stays in this process; errors never include it.
"""
import base64
from concurrent.futures import ThreadPoolExecutor, wait
import json
import mimetypes
from pathlib import Path
import secrets
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

AGENT = "gah-video-studio/1.0"  # the API's CDN rejects the default urllib client name
TYPES = {".png", ".jpg", ".jpeg", ".webp"}
RETRY_CODES = {408, 425, 429, 500, 502, 503, 504, 520, 522, 524}
HINTS = {
    "9:16": "构图：竖版短视频画面，主体和关键内容集中在画面中央约一半宽度的竖条内，左右两侧只放可以裁掉的延展背景。",
    "16:9": "构图：横版视频画面，主体和关键内容集中在画面中部约一半高度的横条内，上下只放可以裁掉的延展背景。",
    "1:1": "构图：方形画面，主体完整居中。",
}
NO_TEXT = "画面里不要出现任何文字、字母、数字、logo 或水印。"


class ImageError(Exception):
    def __init__(self, message, retry=False):
        super().__init__(message)
        self.retry = retry


def settings_from(config, environ):
    config = config or {}
    key = str(config.get("image_api_key") or environ.get("GAH_IMAGE_API_KEY") or "").strip()
    return {
        "key": key,
        "base": str(config.get("image_base_url") or "https://l0veyou.com/v1").rstrip("/"),
        "model": str(config.get("image_model") or "gpt-image-2-6-full"),
        "size": str(config.get("image_size") or "1024x1024"),
        "concurrency": max(1, min(int(config.get("image_concurrency") or 4), 8)),
        "limit": max(1, min(int(config.get("image_batch_limit") or 4), 4)),
        "retries": max(0, min(int(1 if config.get("image_retries") in (None, "") else config["image_retries"]), 3)),
        "timeout": 300,
        "backoff": 5,
    }


def free_path(path):
    if not path.exists():
        return path
    for number in range(2, 1000):
        candidate = path.with_name(f"{path.stem}-{number}{path.suffix}")
        if not candidate.exists():
            return candidate
    raise ImageError(f"{path.name} 的同名文件过多")


def multipart(fields, files):
    boundary = "gah" + secrets.token_hex(12)
    chunks = []
    for name, value in fields.items():
        chunks.append(f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n{value}\r\n'.encode())
    for name, path in files.items():
        mime = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
        head = (f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"; filename="{path.name}"\r\n'
                f"Content-Type: {mime}\r\n\r\n").encode()
        chunks += [head, path.read_bytes(), b"\r\n"]
    chunks.append(f"--{boundary}--\r\n".encode())
    return b"".join(chunks), f"multipart/form-data; boundary={boundary}"


def explain(code, raw):
    try:
        body = json.loads(raw)
        error = body.get("error")
        message = body.get("message") or (error.get("message") if isinstance(error, dict) else error)
    except (ValueError, AttributeError):
        message = ""
    message = str(message or raw[:200].decode("utf-8", "replace")).strip()
    if code == 401:
        return "生图 API Key 无效，请在插件设置里检查"
    if code == 403:
        return f"生图接口拒绝请求（常见原因是余额不足）：{message}"
    if code == 524:
        return "生图接口超时（服务端约 2 分钟未返回）"
    return f"生图接口返回 {code}：{message}"


def request(settings, prompt, reference):
    url = settings["base"] + ("/images/edits" if reference else "/images/generations")
    headers = {"Authorization": "Bearer " + settings["key"], "User-Agent": AGENT}
    if reference:
        body, headers["Content-Type"] = multipart(
            {"model": settings["model"], "prompt": prompt, "size": settings["size"], "n": "1"}, {"image": reference})
    else:
        body = json.dumps({"model": settings["model"], "prompt": prompt, "size": settings["size"], "n": 1},
                          ensure_ascii=False).encode("utf-8")
        headers["Content-Type"] = "application/json"
    try:
        with urllib.request.urlopen(urllib.request.Request(url, data=body, headers=headers),
                                    timeout=settings["timeout"]) as response:
            data = json.loads(response.read())
    except urllib.error.HTTPError as exc:
        raise ImageError(explain(exc.code, exc.read()), retry=exc.code in RETRY_CODES) from None
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise ImageError(f"连接生图接口失败：{type(exc).__name__}", retry=True) from None
    except ValueError:
        raise ImageError("生图接口返回的不是 JSON", retry=True) from None
    entry = (data.get("data") or [{}])[0]
    if entry.get("b64_json"):
        return base64.b64decode(entry["b64_json"])
    if not entry.get("url"):
        raise ImageError("生图接口没有返回图片")
    link = entry["url"]
    fetch = {"User-Agent": AGENT}
    if urllib.parse.urlsplit(link).netloc == urllib.parse.urlsplit(url).netloc:
        fetch["Authorization"] = headers["Authorization"]
    try:
        with urllib.request.urlopen(urllib.request.Request(link, headers=fetch), timeout=120) as response:
            return response.read()
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise ImageError(f"下载生成的图片失败：{type(exc).__name__}", retry=True) from None


def kind(data):
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return ".png"
    if data.startswith(b"\xff\xd8"):
        return ".jpg"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return ".webp"
    return None


def prepare(items, settings, aspect, allow_text):
    if not settings["key"]:
        raise ValueError("未配置生图 API Key。请在插件设置“AI 视频创作”里填写，或设置环境变量 GAH_IMAGE_API_KEY。")
    if not isinstance(items, list) or not items:
        raise ValueError("items 应为非空列表，每项包含 prompt 和 out")
    if len(items) > settings["limit"]:
        raise ValueError(f"单次最多 {settings['limit']} 张，请分批或减少镜头")
    if aspect not in (None, "", *HINTS):
        raise ValueError("aspect 可用 9:16、16:9、1:1")
    jobs = []
    for index, item in enumerate(items, 1):
        if not isinstance(item, dict):
            raise ValueError(f"第 {index} 项应为对象")
        prompt = str(item.get("prompt") or "").strip()
        out = Path(str(item.get("out") or ""))
        if not prompt or len(prompt) > 4000:
            raise ValueError(f"第 {index} 项的 prompt 为空或超过 4000 字")
        if not out.is_absolute() or out.suffix.lower() not in TYPES:
            raise ValueError(f"第 {index} 项的 out 应为 .png/.jpg 绝对路径")
        reference = None
        if item.get("ref"):
            reference = Path(str(item["ref"]))
            if not reference.is_absolute() or not reference.is_file() or reference.suffix.lower() not in TYPES:
                raise ValueError(f"第 {index} 项的 ref 应为已存在图片的绝对路径")
            if reference.stat().st_size > 20 << 20:
                raise ValueError(f"第 {index} 项的参考图超过 20 MiB")
        hints = [HINTS.get(aspect or "", ""), "" if allow_text else NO_TEXT]
        jobs.append({"prompt": prompt, "full": "\n".join([prompt, *[h for h in hints if h]]),
                     "out": out, "ref": reference})
    return jobs


def generate(items, settings, *, aspect=None, allow_text=False, cancelled=None):
    jobs = prepare(items, settings, aspect, allow_text)
    cancelled = cancelled or threading.Event()
    lock = threading.Lock()

    def one(job):
        began = time.monotonic()
        attempts = 0
        while True:
            attempts += 1
            try:
                data = request(settings, job["full"], job["ref"])
                break
            except ImageError as exc:
                if not exc.retry or attempts > settings["retries"] or cancelled.is_set():
                    return {"prompt": job["prompt"][:80], "ok": False, "error": str(exc), "attempts": attempts,
                            "seconds": round(time.monotonic() - began, 1)}
                cancelled.wait(settings["backoff"] * attempts)
        suffix = kind(data)
        if not suffix:
            return {"prompt": job["prompt"][:80], "ok": False, "error": "返回内容不是图片", "attempts": attempts}
        if cancelled.is_set():
            return {"prompt": job["prompt"][:80], "ok": False, "error": "已取消", "attempts": attempts}
        with lock:
            job["out"].parent.mkdir(parents=True, exist_ok=True)
            # Keep the real format; the storyboard must use the returned path.
            target = free_path(job["out"].with_suffix(suffix))
            with target.open("xb") as stream:
                stream.write(data)
        return {"prompt": job["prompt"][:80], "ok": True, "out": str(target), "bytes": len(data),
                "attempts": attempts, "seconds": round(time.monotonic() - began, 1)}

    pool = ThreadPoolExecutor(max_workers=settings["concurrency"], thread_name_prefix="image-gen")
    futures = [pool.submit(one, job) for job in jobs]
    try:
        pending = set(futures)
        while pending and not cancelled.is_set():
            _, pending = wait(pending, timeout=0.5)
    finally:
        pool.shutdown(wait=False, cancel_futures=True)
    results = []
    for job, future in zip(jobs, futures):
        if future.done() and not future.cancelled():
            try:
                results.append(future.result())
            except OSError as exc:
                results.append({"prompt": job["prompt"][:80], "ok": False, "error": f"写入图片失败：{exc}"})
        else:
            results.append({"prompt": job["prompt"][:80], "ok": False, "error": "已取消"})
    made = sum(r["ok"] for r in results)
    return {"generated": made, "failed": len(results) - made, "model": settings["model"], "items": results,
            "note": "使用每项返回的 out 路径；已有同名文件不会被覆盖。"}
