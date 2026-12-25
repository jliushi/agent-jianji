"""Pick complete, non-overlapping shots with a shared time budget across the source files."""
from bisect import bisect_left
from collections import deque
from dataclasses import dataclass
from difflib import SequenceMatcher
import math
import re
from pathlib import Path


# Typical shot length, subtitle treatment, motion weight, pattern for emphasis in the original dialogue.
STYLES = {
    'general': (5, 'bold', 1, r'没想到|结果|原来|居然|突然|竟然|为什么|[！!?？]'),
    'variety': (4, 'variety', 1.3, r'笑死|哈哈|离谱|救命|什么情况|反转|万万没想到|[！!]'),
    'story': (9, 'clean', 0.45, r'后来|直到|终于|但是|其实|难过|感动|记得|原来|没想到'),
    'product': (5, 'bold', 0.65, r'到手|对比|优惠|折|关键|解决|实测|效果|价格|省|免费'),
    'cinema': (7, 'clean', 1.6, r'忽然|终于|最后|永远|再见|如果|真相'),
}


@dataclass
class Shot:
    path: Path
    start: float
    end: float
    score: float
    reason: str
    signature: bytes
    words: str
    cue_ids: frozenset[int] = frozenset()


def keyword_terms(keywords):
    return [s for s in re.split(r'[，,、\s]+', keywords) if s]


def candidates(ranges, features, transcripts, style, keywords, target, search_forms=None):
    typical, _, motion_weight, emphasis = STYLES[style]
    forms = search_forms or {}
    terms = {term: forms.get(term, term).casefold() for term in keyword_terms(keywords)}
    length = min(target, typical)
    starts = {key: [cue['start'] for cue in cues] for key, cues in transcripts.items()}
    for path, start, end, _ in ranges:
        frames, levels = features.get(path, ([], []))
        cues = transcripts.get(str(path), [])
        times = starts.get(str(path), [])
        # Split each usable run once. Snap internal cuts to dialogue boundaries if one is nearby.
        count = max(1, math.ceil((end - start) / length))
        left = start
        for i in range(1, count + 1):
            right = start + (end - start) * i / count
            if times and i < count:
                pos = bisect_left(times, right)
                nearby = cues[max(0, pos - 1):pos + 1]
                boundaries = [c[key] for c in nearby for key in ('start', 'end')]
                near = [t for t in boundaries if left + .4 <= t <= end - .4 and abs(t - right) <= min(1.5, length / 3)
                        and not any(c['start'] < t < c['end'] for c in nearby)]
                if near:
                    right = min(near, key=lambda t: abs(t - right))
            if i == count:
                right = end
            first = max(0, bisect_left(times, left) - 1)
            indices = [j for j in range(first, bisect_left(times, right)) if cues[j]['end'] > left]
            lines = (cues[j]['text'] for j in indices)
            words = ''.join(forms.get(line, line) for line in lines).casefold()
            samples = frames[int(2 * left):math.ceil(2 * right)]
            intensity = levels[int(left):math.ceil(right)]
            motion = sum(sum(abs(x - y) for x, y in zip(a, b)) / len(a)
                         for a, b in zip(samples, samples[1:])) / max(1, len(samples) - 1)
            peak = max(intensity, default=-60)
            change = peak - min(intensity, default=peak)
            reasons = []
            score = min(2, motion / 14) * motion_weight + min(1, max(0, (peak + 40) / 25))
            if motion > 13:
                reasons.append('画面变化')
            if change >= 8 and peak > -30:
                score += 1.2
                reasons.append('声音起伏')
            if re.search(emphasis, words):
                score += 3
                reasons.append('重点台词')
            hits = [term for term, match in terms.items() if match in words]
            if hits:
                score += 10 + len(hits)
                reasons.append('命中“' + hits[0] + '”')
            signature = b''.join(samples[min(len(samples)-1, int(len(samples)*p))] for p in (.15, .5, .85)) if samples else b''
            yield Shot(path, left, right, score, ' · '.join(reasons) or '保留上下文', signature,
                       re.sub(r'\W+', '', words), frozenset(indices))
            left = right


def duplicate(shot, chosen):
    for other in chosen:
        if abs((other.end - other.start) - (shot.end - shot.start)) > .75:
            continue
        # Two portions of one utterance are different footage, even when their subtitle text is identical.
        if shot.path == other.path and not shot.cue_ids.isdisjoint(other.cue_ids):
            continue
        if min(len(shot.words), len(other.words)) >= 7:
            if SequenceMatcher(None, shot.words, other.words).ratio() > .9:
                return True
            # A talking head can have an almost stationary background while saying different things.
            continue
        if shot.signature and other.signature:
            difference = sum(abs(x - y) for x, y in zip(shot.signature, other.signature))
            if difference <= 3 * len(shot.signature):
                return True
    return False


def pick(shots, seconds, count, dedupe):
    ranked = deque(sorted(shots, key=lambda s: -s.score))
    selected = []
    outputs = []
    carry = None
    for index in range(count):
        # Quantize source boundaries once. Rounding every cut independently can overrun a long montage.
        left = math.floor(seconds * 1000)
        chosen = []
        while (ranked or carry) and left >= 34:
            if carry:
                shot, start = carry
                carry = None
            else:
                shot = ranked.popleft()
                if dedupe and duplicate(shot, selected):
                    continue
                selected.append(shot)
                start = round(shot.start * 1000)
            available = round(shot.end * 1000) - start
            duration = min(available, left)
            if duration < 34:
                continue
            if available - duration >= 34 and index < count - 1:
                carry = (shot, start + duration)
            elif available > duration:
                start += (available - duration) // 2
            chosen.append((shot, start / 1000, (start + duration) / 1000))
            left -= duration
        if chosen:
            # Keep the strongest scene first, including any adjacent lead-in from the same dialogue.
            hook = chosen[0]
            chosen.sort(key=lambda row: (str(row[0].path), row[1]))
            start = chosen.index(hook)
            stop = start + 1
            while start and continues(chosen[start - 1], chosen[start]):
                start -= 1
            while stop < len(chosen) and continues(chosen[stop - 1], chosen[stop]):
                stop += 1
            chosen = chosen[start:stop] + chosen[:start] + chosen[stop:]
            outputs.append([clip(s.path, a, b, s.reason) for s, a, b in chosen])
    return outputs


def continues(previous, current):
    return (previous[0].path == current[0].path and previous[2] == current[1]
            and bool(previous[0].words or current[0].words))


def clip(path, start, end, reason=''):
    return {'video': str(path), 'in': round(start, 3), 'out': round(end, 3), 'audio': 'keep', 'note': reason}
