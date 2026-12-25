"""Run with pytest from the plugin directory. Media tests require FFmpeg and FFprobe."""
import importlib.util
import json
from pathlib import Path
import shutil
import subprocess
import sys
import threading

import pytest


root = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('jianji_test', root / 'main.py', submodule_search_locations=[str(root)])
plugin = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = plugin
spec.loader.exec_module(plugin)
edit = plugin.autoedit
highlights = edit.highlights
needs_ffmpeg = pytest.mark.skipif(not (shutil.which('ffmpeg') and shutil.which('ffprobe')), reason='needs FFmpeg')


def length(group):
    return sum(clip['out'] - clip['in'] for clip in group)


def test_budget_crosses_files_and_gaps():
    ranges = [(Path(str(i)), 0, 10, []) for i in range(10)]
    assert length(edit.select(ranges, 30)) == pytest.approx(30)
    split = [(Path('x'), 1, 4, []), (Path('x'), 11, 15, [])]
    shots = edit.select(split, 30)
    assert length(shots) == pytest.approx(7)
    assert all(1 <= clip['in'] < clip['out'] <= 4 or 11 <= clip['in'] < clip['out'] <= 15 for clip in shots)


def test_batch_carries_only_unused_footage():
    shots = highlights.candidates([(Path('x'), 0, 16, [])], {}, {}, 'general', '', 6)
    groups = highlights.pick(shots, 6, 4, False)
    assert [length(group) for group in groups] == pytest.approx([6, 6, 4])
    spans = sorted((c['in'], c['out']) for g in groups for c in g)
    assert all(a[1] <= b[0] for a, b in zip(spans, spans[1:]))


def test_keywords_beat_duplicates():
    sources = [(Path(f'{i}.mp4'), 0, 5, []) for i in range(3)]
    features = {path: ([bytes([50])] * 10, []) for path, *_ in sources}
    lines = {'2.mp4': [{'start': 1, 'end': 3, 'text': '实测价格'}]}
    shots = highlights.candidates(sources, features, lines, 'product', '价格', 5)
    groups = highlights.pick(shots, 5, 3, True)
    assert len(groups) == 1 and groups[0][0]['video'] == '2.mp4'


def test_revision_uses_original_bounds():
    from jianji_test.cut_jobs import revise
    clip = dict(highlights.clip(Path('one.mp4'), 2, 3), duration=4)
    plan = {'outputs': [[clip]]}
    for patch in ({'video': 'other.mp4'}, {'in': -1}, {'out': 5, 'duration': 9}, {'out': 1}, {'in': 'nan'}):
        with pytest.raises(ValueError):
            revise(plan, [[{**clip, **patch}]])
    revised = revise(plan, [[{**clip, 'in': 1, 'note': '调整切点'}]])
    assert length(revised['outputs'][0]) == 2 and clip['in'] == 2


@needs_ffmpeg
def test_tracking_caption_and_audio_cache(tmp_path):
    source = tmp_path / 'clip.mp4'
    subprocess.run(['ffmpeg', '-v', 'error', '-f', 'lavfi', '-i', 'testsrc2=s=480x270:r=25:d=2',
                    '-f', 'lavfi', '-i', 'anullsrc=r=48000:cl=mono:d=2', '-shortest', str(source)], check=True)
    board = {'size': '240x320', 'source_captions': [{'start': .1, 'end': 1.2, 'text': '字幕'}],
             'scenes': [{'video': str(source), 'in': 0, 'out': 1.5, 'fit': 'crop',
                         'track': [[.1, .1], [.7, .9], [1.2, .4]]}]}
    plan = tmp_path / 'board.json'
    for index, mode in enumerate(['original', 'denoise', 'dialogue', 'dialogue']):
        plan.write_text(json.dumps({**board, 'audio_mode': mode}), encoding='utf8')
        result = edit.storyboard.build(plan, tmp_path / f'out{index}.mp4')
        assert result['seconds'] == pytest.approx(1.5, abs=.04)
        assert result['cached_scenes'] == int(index == 3)
        assert result['captions'] == 1 and result['audio'] == 'aac'
    plan = edit.prepare({'path': str(source), 'seconds': 10, 'count': 2}, threading.Event())
    assert len(plan['outputs']) == 1 and length(plan['outputs'][0]) == 2 and plan['warnings']


def test_cancellation_interrupts_process():
    stop = threading.Event()
    timer = threading.Timer(.1, stop.set)
    timer.start()
    try:
        with pytest.raises(RuntimeError, match='取消'):
            edit.media.run([sys.executable, '-c', 'import time; time.sleep(5)'], cancelled=stop, timeout=2)
    finally:
        timer.cancel()
