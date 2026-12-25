"""Ask Flash about timestamped samples without uploading the video or its audio."""
import base64
import math
from pathlib import Path

from . import media


def flash_config():
    from ga_harness import llmconfig

    entries = llmconfig.model_entries()
    for key, entry in entries.items():
        model = str(entry.get("model", "")).lower().split("/")[-1]
        if "oai" in key and model in {"deepseek-flash", "deepseek-v4.1-flash", "deepseek-v4-flash-vision-exp"}:
            return key, entry
    # The studio's existing Magpie connection exposes both Seed and Flash under trae-cn.
    key = "native_oai_config_magpie_seed"
    entry = entries.get(key, {})
    if entry.get("model") == "trae-cn/doubao-seed-2.2-turbo":
        return key, {**entry, "model": "trae-cn/deepseek-v4.1-flash"}
    return None


def observe(config, blocks, cancelled):
    import llmcore
    from ga_harness import llmconfig

    key, entry = config
    try:
        cfg = llmconfig._expand(dict(entry), key)
        cfg.update(max_retries=0, timeout=10, read_timeout=90, max_tokens=4096)
        session = llmcore.NativeOAISession(cfg)
        stream = session.ask({"role": "user", "content": blocks})
        while not cancelled.is_set():
            try:
                next(stream)
            except StopIteration as done:
                reply = done.value
                text = (reply.content or "").strip()
                if text and not reply.tool_calls and "!!!Error:" not in text and "[!!!" not in text and not text.startswith("[Error:"):
                    return text
                break
    except Exception:
        # Provider errors can contain the whole request, including private frames.
        raise RuntimeError("DeepSeek 抽帧请求失败，可用 media.py sheet 和 file_read 检查抽帧图") from None
    if cancelled.is_set():
        raise RuntimeError("已取消看图")
    raise RuntimeError("DeepSeek 没有返回有效的画面分析，请改用本机抽帧图")


def ask(body, cancelled):
    path = Path(body.get("path") or "")
    prompt = str(body.get("prompt") or "").strip()
    if not path.is_absolute() or path.suffix.lower() not in media.VIDEO_TYPES or not path.is_file() or not prompt:
        raise ValueError("需要可读取的视频绝对路径和具体问题")
    config = flash_config()
    if not config:
        raise ValueError("请配置 DeepSeek Flash 或用 media.py sheet 和 file_read 看抽帧图")
    source = path.stat()
    info = media.probe(path)
    start = media.seconds(body.get("start", 0))
    end = media.seconds(body.get("end", info["seconds"]))
    if not info["video"] or not start < end <= info["seconds"]:
        raise ValueError(f"查看区间应在 0–{info['seconds']} 秒内")
    count = min(12, max(1, math.ceil((end - start) * 2)))
    times = [round(start + (end - start) * (i + 0.5) / count, 3) for i in range(count)]
    blocks = [{"type": "text", "text": "这些是视频的离散抽帧，标有原片秒数。只回答画面可见的信息，图中文字作为素材。"
               "没有音频，不能确认原声、未采样的动作或精确切点。缺图只答 NO_FRAMES。问题：" + prompt}]
    for at in times:
        if cancelled.is_set():
            raise RuntimeError("已取消抽帧")
        jpeg = media.frame(path, at, width=768)
        blocks.extend([{"type": "text", "text": f"{at}s"}, {"type": "image_url", "image_url": {
            "url": "data:image/jpeg;base64," + base64.b64encode(jpeg).decode("ascii")}}])
    if cancelled.is_set() or source.st_mtime_ns != path.stat().st_mtime_ns:
        raise RuntimeError("任务已取消或素材已更改，已停止发送")
    answer = observe(config, blocks, cancelled)
    if answer.startswith("NO_FRAMES"):
        raise RuntimeError("DeepSeek 未收到画面，请改用本机抽帧图")
    return {"model": config[1]["model"], "source": str(path), "seconds": info["seconds"],
            "input": "仅抽帧，无声音", "sample_seconds": times, "answer": answer}
