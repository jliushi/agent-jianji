"""Run speech, tracking and editable draft libraries outside the host Python process."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tomllib
from tempfile import TemporaryDirectory

PLUGIN = tomllib.loads(Path(__file__).with_name('plugin.toml').read_text(encoding='utf8'))['name']


def invoke(action, payload, cancelled):
    from ga_harness.packages import python_for
    packages = {'draft': ['pyJianYingDraft'], 'track': ['opencv-python-headless'],
                'transcribe': ['pysubs2'] if payload.get('model') == 'existing' else ['faster-whisper', 'pysubs2']}
    python = python_for(PLUGIN, packages[action])
    with TemporaryDirectory() as folder:
        request = Path(folder) / 'input.json'
        request.write_text(json.dumps(payload, ensure_ascii=False), encoding='utf8')
        result = Path(folder) / 'result.json'
        with subprocess.Popen([python, '-X', 'utf8', str(Path(__file__).resolve()), action, str(request), str(result)],
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                              creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0)) as process:
            while process.poll() is None:
                if cancelled.wait(0.25):
                    process.kill()
                    raise RuntimeError('已取消剪辑')
        if not result.exists():
            raise ValueError('本机处理组件启动失败，请在插件设置中安装依赖')
        response = json.loads(result.read_text(encoding='utf8'))
        if 'error' in response:
            raise ValueError(response['error'])
        return response['data']


def read_subtitles(path):
    import pysubs2
    try:
        track = pysubs2.load(path, encoding='utf-8-sig')
    except UnicodeDecodeError:
        track = pysubs2.load(path, encoding='gb18030')
    return [{'start': max(0, row.start) / 1000, 'end': row.end / 1000, 'text': row.plaintext.strip()}
            for row in sorted(track) if row.is_text and row.plaintext.strip() and row.end > max(0, row.start)]


def phrases(segments):
    for segment in segments:
        if not segment.words:
            if segment.text.strip():
                yield dict(start=segment.start, end=segment.end, text=segment.text.strip())
            continue
        phrase = ''
        for word in segment.words:
            if not phrase:
                start = word.start
            phrase += word.word
            if len(phrase) >= 15 or word.end - start >= 3.5 or phrase.endswith(tuple('，。！？!?,.')):
                if phrase.strip() and word.end > start:
                    yield dict(start=start, end=word.end, text=phrase.strip())
                phrase = ''
        if phrase.strip() and segment.end > start:
            yield dict(start=start, end=segment.end, text=phrase.strip())


def transcribe(request):
    results = {}
    model = None
    for source, subtitle in request['files'].items():
        if subtitle:
            results[source] = read_subtitles(subtitle)
            continue
        if model is None:
            from faster_whisper import WhisperModel
            model = WhisperModel(os.environ.get('GAH_WHISPER_MODEL') or request['model'], device='cpu',
                                 compute_type='int8', cpu_threads=min(6, os.cpu_count() or 2))
        segments, _ = model.transcribe(source, vad_filter=True, beam_size=3, word_timestamps=True,
                                       condition_on_previous_text=False)
        results[source] = list(phrases(segments))
    # Whisper can return traditional characters for Mandarin. Only normalize the search index.
    try:
        from opencc import OpenCC
    except ImportError:  # Previously installed subtitle environments still support exact matching.
        return results, {}
    converter = OpenCC('t2s')
    texts = {cue['text'] for cues in results.values() for cue in cues}
    texts.update(request.get('terms', []))
    search_forms = {}
    for text in texts:
        simplified = converter.convert(text)
        if simplified != text:
            search_forms[text] = simplified
    return results, search_forms


def track(request):
    import cv2
    face = cv2.CascadeClassifier(cv2.data.haarcascades + 'haarcascade_frontalface_default.xml')
    if face.empty():
        raise ValueError('缺少人脸检测模型')
    results = []
    for clip in request['clips']:
        camera = cv2.VideoCapture(clip['video'])
        try:
            if not camera.isOpened():
                raise ValueError('无法读取跟踪素材 ' + Path(clip['video']).name)
            points = []
            focus = None
            span = clip['out'] - clip['in']
            steps = min(60, max(1, round(span * 3)))
            for i in range(steps):
                t = span * (i + 0.5) / steps
                camera.set(cv2.CAP_PROP_POS_MSEC, 1000 * (clip['in'] + t))
                ok, frame = camera.read()
                if not ok:
                    continue
                height, width = frame.shape[:2]
                visible = height / width * request['aspect']
                if visible >= 0.99:
                    break
                gray = cv2.cvtColor(cv2.resize(frame, (480, max(1, round(480 * height / width)))), cv2.COLOR_BGR2GRAY)
                faces = face.detectMultiScale(gray, 1.12, 5, minSize=(22, 22))
                if len(faces):
                    x, _, w, _ = max(faces, key=lambda f: f[2] * f[3])
                    desired = min(1, max(0, ((x + w / 2) / 480 - visible / 2) / (1 - visible)))
                    focus = desired if focus is None else 0.55 * focus + 0.45 * desired
                if focus is not None:
                    points.append([round(t, 4), round(focus, 4)])
            results.append(points)
        finally:
            camera.release()
    return results


def draft(request):
    import pyJianYingDraft as jy
    dest = Path(request['destination'])
    with TemporaryDirectory(dir=dest.parent) as tmp:
        project = jy.DraftFolder(tmp).create_draft(dest.name, request['width'], request['height'])
        video = project.append_track(jy.TrackSpec(jy.TrackType.video, '原片'))
        cursor = 0
        materials = {}
        for clip in request['clips']:
            path = clip['video']
            if path not in materials:
                materials[path] = jy.VideoMaterial(path)
            material = materials[path]
            start = round(clip['in'] * jy.SEC)
            end = min(round(clip['out'] * jy.SEC), material.duration)
            duration = end - start
            project.add_segment(jy.VideoSegment(material, jy.Timerange(cursor, duration),
                                                 source_timerange=jy.Timerange(start, duration)), video)
            cursor += duration
        if request.get('srt'):
            project.import_srt(request['srt'], '原声字幕')
        project.save()
        (Path(tmp) / dest.name).rename(dest)
    return str(dest)


if __name__ == '__main__':
    action, source, output = sys.argv[1:]
    try:
        payload = json.loads(Path(source).read_text(encoding='utf8'))
        answer = {'data': {'transcribe': transcribe, 'track': track, 'draft': draft}[action](payload)}
    except ImportError as error:
        answer = {'error': f'请在插件设置安装剪辑依赖，缺少组件 {error.name}'}
    except Exception as error:
        answer = {'error': f'{type(error).__name__} {str(error)[:400]}'}
    Path(output).write_text(json.dumps(answer, ensure_ascii=False), encoding='utf8')
