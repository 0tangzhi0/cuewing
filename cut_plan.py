import re
from collections import Counter


def ranges_for(clip):
    return clip.get('ranges') or [(round(clip['start'] * 1000), round(clip['end'] * 1000))]


def validated_ranges(values, duration=None):
    parts = []
    for start, end in values:
        if type(start) is not int or type(end) is not int or start < 0 or end <= start:
            raise ValueError('每段的起点需早于终点。')
        if duration is not None and end > duration:
            raise ValueError('保留区间超出了回放时长。')
        if parts and start < parts[-1][1]:
            raise ValueError('请按原片时间排列，各段不能重叠。')
        if parts and start == parts[-1][1]:
            parts[-1] = (parts[-1][0], end)
        else:
            parts.append((start, end))
    if not parts:
        raise ValueError('请至少保留一个区间。')
    return parts


def sample_parts(parts, fractions):
    total = sum(b-a for a,b in parts)
    moments = []
    for fraction in fractions:
        offset = min(total-1, max(0, round(total * fraction)))
        for a,b in parts:
            if offset < b-a:
                moments.append((a+offset)/1000)
                break
            offset -= b-a
    return moments


def visible_cue(a, b, start, end):
    """Drop only a tiny clipped tail/head of a much longer utterance."""
    overlap = min(end, b) - max(start, a)
    return overlap > 0 and not (overlap < 450 and overlap < (b-a)/4)


def exclusive_recommendations(clips, comparison):
    other=[item for item in comparison if not item.get('reserve')]
    def overlaps(clip, item):
        if clip['category']!=item['category']:
            return False
        shared=min(clip['end'],item['end'])-max(clip['start'],item['start'])
        span=max(clip['end'],item['end'])-min(clip['start'],item['start'])
        return shared>0 and shared>=0.5*span
    return [clip for clip in clips if not clip.get('reserve') and not any(overlaps(clip,item) for item in other)]


def temporal_match(bounds, candidates):
    a,b = bounds
    best, longest = None, 0
    for clip in candidates:
        c,d = round(clip['start']*1000), round(clip['end']*1000)
        overlap = max(0,min(b,d)-max(a,c))
        if overlap > longest:
            best, longest = clip, overlap
    if not best:
        return None, 0, 0
    return best, longest/(b-a), longest/(1000*(best['end']-best['start']))


def timeline_rows(rows, parts):
    result = []
    offset = 0
    for start, end in parts:
        for a, b, original, translation in rows:
            a_ms,b_ms = round(a*1000),round(b*1000)
            left, right = max(a_ms, start), min(b_ms, end)
            if visible_cue(a_ms,b_ms,start,end):
                result.append(((offset + left - start) / 1000, (offset + right - start) / 1000,
                               original, translation))
        offset += end - start
    return result


def related_clips(selected, clips):
    def tokens(clip):
        text = (clip['title'] + ' ' + clip.get('summary', '')).casefold()
        for word in ('主播','观众','直播','随后','片段','引发','调侃','自己','表示','游戏','闲聊'):
            text = text.replace(word, ' ')
        groups = re.findall(r'[\u3400-\u9fff]+|[a-z0-9]+', text)
        return {token for group in groups for token in
                ([group] if group.isascii() else [group[i:i+2] for i in range(len(group)-1)])}
    candidates = [(c,tokens(c)) for c in clips if c != selected and c['category'] != 'song']
    base = tokens(selected)
    freq = Counter(t for _, words in candidates for t in words)
    ranked = []
    for clip, words in candidates:
        common = words & base
        score = sum(1 / freq[t] for t in common) / max(1, min(len(words), len(base))) ** 0.5
        if len(common) >= 2 and score >= 0.28:
            ranked.append((score, clip))
    return [c for _, c in sorted(ranked, key=lambda pair: -pair[0])[:8]]


def group_related(clips):
    pending = list(clips)
    ordered = []
    while pending:
        first = pending.pop(0)
        ordered.append(first)
        if first['category'] == 'song':
            continue
        for other in related_clips(first, pending):
            ordered.append(other)
            pending.remove(other)
    return ordered


def song_marks(job, start, end, window):
    cues = []
    lines = []
    from storage import read_json
    for index in range(max(0, (start-30000)//window), end//window+1):
        data = read_json(job / f'audio-{index:03d}.json') or {}
        cues.extend(c for c in data.get('cues', []) if start/1000 <= c['start'] < end/1000)
        lines.extend(line for line in data.get('lines', []) if start/1000-30 <= line[0] < start/1000+5)
    vocal = [c for c in cues if c.get('singing', 0) >= 0.45]
    marks = {}
    if lines:
        marks['疑似报幕'] = round(lines[-1][0]*1000)
    if vocal:
        marks['疑似起唱'] = round(vocal[0]['start']*1000)
        tail = vocal[-1]['end']
        for c in cues:
            if c['start'] < vocal[-1]['end']:
                continue
            if c['start'] > tail + 2 or c.get('music', 0) < 0.45 or c.get('speech', 0) >= 0.65:
                break
            tail = c['end']
        marks['疑似尾奏结束'] = min(end, round(tail*1000))
    return marks

