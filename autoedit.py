"""Create an editable rough cut from a file or a directory of footage."""
import json
import math
import os
from pathlib import Path
import re
import threading
from tempfile import mkdtemp, TemporaryDirectory

from . import highlights, local_tools, media, storyboard

_publishing = threading.Lock()


def footage(folder):
    for root, dirs, files in os.walk(folder):
        dirs[:] = sorted(d for d in dirs if not d.startswith(".") and d not in {"成片", "node_modules", "__pycache__"})
        yield Path(root), sorted(files)


def sources(path):
    if not path.is_absolute():
        raise ValueError("请提供素材绝对路径")
    if path.is_file() and path.suffix.lower() in media.VIDEO_TYPES:
        return [path]
    paths = [root / name for root, files in footage(path) for name in files
             if Path(name).suffix.lower() in media.VIDEO_TYPES]
    if not paths:
        raise ValueError("素材目录中找不到可剪辑的视频")
    return paths


def scan(path, info=None, features=None, cancelled=None):
    info = info or media.probe(path)
    duration = media.seconds(info["seconds"])
    if not info["video"] or not duration:
        raise ValueError(f"{path.name} 没有可用的视频轨或时长")
    video_filter = "blackdetect=d=0.3:pix_th=0.05"
    if features is not None:
        video_filter += ",fps=2,scale=16:9:flags=area,format=gray"
    command = ["ffmpeg", "-nostdin", "-hide_banner", "-nostats", "-xerror", "-i", str(path),
               "-map", "0:V:0", "-vf", video_filter]
    command += ["-f", "rawvideo", "pipe:1"] if features is not None else ["-f", "null", "-"]
    if info["audio"]:
        audio_filter = "silencedetect=n=-42dB:d=1.2"
        if features is not None:
            audio_filter += (",aresample=8000,asetnsamples=n=8000:p=0,astats=metadata=1:reset=1,"
                             "ametadata=mode=print:key=lavfi.astats.Overall.RMS_level")
        command += ["-map", "0:a:0", "-af", audio_filter, "-f", "null", "-"]
    result = media.run(command, cancelled=cancelled)
    log = result.stderr.decode("utf-8", "replace")
    if features is not None:
        frames = [result.stdout[i:i+144] for i in range(0, len(result.stdout), 144)]
        levels = [max(-65, float(x)) for x in re.findall(r"Overall.RMS_level=(-?\d+(?:\.\d+)?|-inf)", log)]
        features[path] = frames, levels
    gaps = [(float(a), float(b)) for a, b in re.findall(r"black_start:([\d.]+) black_end:([\d.]+)", log)]
    starts = re.findall(r"silence_start: ([\d.]+)", log)
    ends = re.findall(r"silence_end: ([\d.]+)", log)
    pauses = [(float(a), float(b)) for a, b in zip(starts, ends)]
    # A silent camera recording is still usable. Leave breathing room around speech.
    if sum(b - a for a, b in pauses) < duration - 0.4:
        gaps.extend((a + 0.15, b - 0.15) for a, b in pauses)
    ranges = []
    cursor = 0.0
    for start, end in sorted(gaps) + [(duration, duration)]:
        start = min(start, duration)
        if start - cursor >= 0.3:
            ranges.append((path, cursor, start, []))
        cursor = max(cursor, end)
    if duration - cursor >= 0.3:
        ranges.append((path, cursor, duration, []))
    return ranges


def select(ranges, seconds):
    """Sample evenly from the usable timeline. Never reuse footage to fill a shortfall."""
    available = sum(end - start for _, start, end, _ in ranges)
    if not available:
        raise ValueError("素材中没有足够长的非黑屏片段")
    budget = min(seconds, available)
    count = max(1, math.ceil(budget / 5))
    stride = available / count
    length = budget / count
    clips = []
    # A sampling window can cross any number of files. Intersect each file with the
    # same centered interval, rather than granting the whole window to every file.
    margin = (stride - length) / 2
    offset = 0.0
    for path, start, end, _ in ranges:
        first = int(offset / stride)
        last = min(count, math.ceil((offset + end - start) / stride))
        for index in range(first, last):
            window = index * stride + margin - offset + start
            begin, stop = max(start, window), min(end, window + length)
            if stop - begin >= 1 / 30:
                clips.append(highlights.clip(path, begin, stop))
        offset += end - start
    if not clips:
        raise ValueError("片段过于零碎，请缩小素材范围或增加成片时长")
    return clips


def checkpoint(cancelled):
    if cancelled.is_set():
        raise RuntimeError('已取消剪辑')


def transcripts_for(files, body, cancelled, keywords):
    mode = body.get('subtitles', 'existing')
    if mode not in ('none', 'existing', 'tiny', 'small'):
        raise ValueError('字幕模式无效')
    if mode == 'none':
        return {}, {}
    jobs = {}
    for path, info in files.items():
        subtitle = next((path.with_suffix(ext) for ext in ('.srt', '.vtt', '.ass', '.ssa')
                         if path.with_suffix(ext).is_file()), None)
        if subtitle or (mode != 'existing' and info['audio']):
            jobs[str(path)] = str(subtitle) if subtitle else None
    if not jobs:
        return {}, {}
    request = {'files': jobs, 'model': mode, 'terms': highlights.keyword_terms(keywords)}
    return local_tools.invoke('transcribe', request, cancelled)


def prepare(body, cancelled, progress=lambda message: None):
    paths = sources(Path(body.get('path') or ''))
    seconds = storyboard.number(body.get('seconds', 30), '目标秒数', 1, 600)
    count = storyboard.number(body.get('count', 1), '出片数量', 1, 20)
    if not count.is_integer():
        raise ValueError('出片数量应为整数')
    width, height = storyboard.frame_size(body.get('size'))
    style = body.get('style', 'general')
    if style not in highlights.STYLES:
        raise ValueError('未知剪辑风格')
    mode = body.get('audio_mode', 'original')
    if mode not in ('original', 'denoise', 'dialogue'):
        raise ValueError('请选择原声、降噪或人声增强')
    smart = body.get('smart', True) or count > 1 or body.get('dedupe')
    features = {} if smart else None
    files = {}
    ranges = []
    for index, path in enumerate(paths, 1):
        checkpoint(cancelled)
        progress(f'分析素材 {index}/{len(paths)} · {path.name}')
        files[path] = media.probe(path, cancelled)
        ranges.extend(scan(path, files[path], features, cancelled))
    if not ranges:
        raise ValueError('素材中没有足够长的非黑屏片段')
    checkpoint(cancelled)
    progress('正在处理原声和字幕')
    keywords = str(body.get('keywords') or '').strip()[:300]
    transcripts, search_forms = transcripts_for(files, body, cancelled, keywords)
    warnings = []
    if body.get('subtitles') in ('small', 'tiny') and not any(transcripts.values()):
        warnings.append('未识别到台词，请检查音轨或在分镜中补充字幕')
    elif body.get('subtitles') == 'existing' and not any(transcripts.values()):
        warnings.append('未找到同名字幕。需要转写原声时，选择快速识别或精细识别。')
    if smart:
        shots = highlights.candidates(ranges, features, transcripts, style, keywords, seconds, search_forms)
        outputs = highlights.pick(shots, seconds, int(count), body.get('dedupe', False))
        if keywords and not any('命中' in c['note'] for group in outputs for c in group):
            warnings.append('未命中关键词，已按画面变化、音量和可用台词选镜')
    else:
        outputs = [select(ranges, seconds)]
    if not outputs:
        raise ValueError('素材中没有可用镜头')
    if len(outputs) < count:
        warnings.append(f'不重复的素材仅够剪出 {len(outputs)} 条')
    for index, group in enumerate(outputs, 1):
        duration = sum(clip['out'] - clip['in'] for clip in group)
        if duration < seconds - .05:
            warnings.append(f'第 {index} 条可用素材共 {duration:.2f} 秒，短于目标 {seconds:g} 秒')
        for clip in group:
            clip['duration'] = files[Path(clip['video'])]['seconds']
            clip['out'] = min(clip['out'], clip['duration'])
            clip['cues'] = [cue for cue in transcripts.get(clip['video'], [])
                            if cue['start'] < clip['out'] and cue['end'] > clip['in']]
    return {'outputs': outputs, 'width': width, 'height': height, 'style': style, 'seconds': seconds,
            'path': str(body['path']), 'count': int(count), 'subtitles': body.get('subtitles', 'existing'),
            'keywords': keywords, 'dedupe': bool(body.get('dedupe')),
            'audio_mode': mode, 'tracking': body.get('tracking') is True, 'draft': body.get('draft') is True,
            'sources': len(paths), 'warnings': warnings}


def build_board(plan, group, cancelled):
    width, height = plan['width'], plan['height']
    board = {'size': f'{width}x{height}', 'voice': '', 'transition': 'cut', 'scenes': [],
             'caption_style': highlights.STYLES[plan['style']][1], 'audio_mode': plan['audio_mode']}
    if plan['tracking']:
        tracks = local_tools.invoke('track', {'clips': group, 'aspect': width / height}, cancelled)
    else:
        tracks = [[] for _ in group]
    timeline = 0.0
    entries = []
    last_cue = None
    for clip, points in zip(group, tracks):
        scene = {key: clip[key] for key in ('video', 'in', 'out', 'audio', 'note')}
        if points:
            scene.update(fit='crop', track=points)
        board['scenes'].append(scene)
        for cue in sorted(clip['cues'], key=lambda c: c['start']):
            begin = timeline + max(0, cue['start'] - clip['in'])
            end = timeline + min(clip['out'], cue['end']) - clip['in']
            if entries:
                begin = max(begin, entries[-1]['end'])
            if end - begin >= .04 and cue['text'].strip():
                identity = (clip['video'], cue['start'], cue['end'], cue['text'])
                if last_cue == identity and entries[-1]['end'] == round(begin, 3):
                    entries[-1]['end'] = round(end, 3)
                else:
                    entries.append({'start': round(begin, 3), 'end': round(end, 3), 'text': cue['text'].strip()})
                last_cue = identity
        timeline += clip['out'] - clip['in']
    board['source_captions'] = entries
    return board


def destinations(target):
    return {'file': target, 'srt': target.with_suffix('.srt'),
            'cover': target.with_name(target.stem + '_封面.jpg'), 'draft': target.with_name(target.stem + '_草稿')}


def publish(result, target):
    # Two sessions can share a workspace. Allocate one version for the entire set at commit time.
    with _publishing:
        while any(os.path.lexists(p) for p in destinations(target).values()):
            target = storyboard.next_version(target)
        saved = []
        try:
            for key, dest in destinations(target).items():
                if key not in result:
                    continue
                if key == 'draft':
                    Path(result[key]).rename(dest)
                else:
                    media.publish(Path(result[key]), dest)
                    saved.append(dest)
                result[key] = str(dest)
        except OSError:
            for path in saved:
                path.unlink(missing_ok=True)
            raise
        result['check']['file'] = str(target)


def render(plan, team, cancelled, output=None, progress=lambda message: None, completed=lambda result: None):
    target = Path(output or Path(team['workspace']) / '成片' / '自动剪辑_v1.mp4')
    if not target.is_absolute() or target.suffix.lower() != '.mp4':
        raise ValueError('请提供成片 .mp4 绝对路径')
    root = Path(team['team_dir']) / 'cuts'
    root.mkdir(parents=True, exist_ok=True)
    target.parent.mkdir(parents=True, exist_ok=True)
    results = []
    for index, group in enumerate(plan['outputs'], 1):
        checkpoint(cancelled)
        progress(f'合成第 {index}/{len(plan["outputs"])} 条视频')
        board = build_board(plan, group, cancelled)
        folder = Path(mkdtemp(prefix='auto-', dir=root))
        file = folder / 'storyboard.json'
        file.write_text(json.dumps(board, ensure_ascii=False, indent=2), encoding='utf8')
        checkpoint(cancelled)
        with TemporaryDirectory(dir=target.parent, prefix='.cut-') as staging:
            paths = destinations(Path(staging) / target.name)
            result = storyboard.build(file, paths['file'], cancelled)
            progress(f'检查第 {index} 条成片')
            result.update(storyboard=str(file), sources=plan['sources'], check=media.check(paths['file'], cancelled))
            result['warnings'].extend(plan['warnings'])
            if abs(result['seconds'] - plan['seconds']) > .2:
                result['warnings'].append(f'目标 {plan["seconds"]:g} 秒，当前分镜实际导出 {result["seconds"]:g} 秒')
            if plan['tracking'] and not any(scene.get('track') for scene in board['scenes']):
                result['warnings'].append('未检测到需要跟随的人脸，已用默认构图')
            entries = [{**cue, 'end': min(cue['end'], result['seconds'])} for cue in board['source_captions']
                       if cue['start'] < result['seconds'] - .01]
            if entries:
                media.subtitles(paths['srt'], entries, result['seconds'])
                result['srt'] = str(paths['srt'])
            if plan['draft']:
                progress(f'生成第 {index} 条剪映草稿')
                try:
                    result['draft'] = local_tools.invoke('draft', {
                        'destination': str(paths['draft']), 'clips': group,
                        'width': plan['width'], 'height': plan['height'], 'srt': result.get('srt')}, cancelled)
                except ValueError as exc:
                    result['warnings'].append(f'剪映草稿导出失败，已保存视频。{exc}')
            checkpoint(cancelled)
            publish(result, target)
        completed(result)
        results.append(result)
    return results


def edit(body, team, cancelled):
    plan = prepare(body, cancelled)
    results = render(plan, team, cancelled, output=body.get('output'))
    if len(results) == 1:
        return results[0]
    return {'videos': results, 'warnings': plan['warnings']}
