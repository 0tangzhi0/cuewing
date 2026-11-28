"""Local editorial decisions shared by the preview and publication export."""
import hashlib

from PySide6.QtCore import QLockFile
from storage import DATA, read_json, write_json


def modify_mapping(path, apply):
    path.parent.mkdir(parents=True, exist_ok=True)
    lock = QLockFile(str(path) + '.lock')
    if not lock.tryLock(500):
        raise OSError('另一窗口正在保存，请稍后再试。')
    try:
        values = read_json(path) or {}
        apply(values)
        write_json(path, values)
    finally:
        lock.unlock()


def update_mapping(path, changes):
    def apply(values):
        for key,value in changes.items():
            if value is None:
                values.pop(key,None)
            else:
                values[key]=value
    modify_mapping(path,apply)


def glossary_path():
    return DATA / 'drafts' / 'glossary.json'


def corrections_path(job, track):
    return job.parent.parent / 'drafts' / f'{job.name}-translations-{track}.json'


def correction_key(row):
    return hashlib.sha256(row[2].strip().encode()).hexdigest()[:20]


def save_translation(job, track, row, translation, *, original=None):
    start, end = (round(t * 1000) for t in row[:2])
    key = f'{correction_key(row)}:{start}:{end}'
    def apply(values):
        previous=values.get(key,[])
        source=original if original is not None else (previous[3] if len(previous)>3 else '')
        value=[start,end,translation]
        if source and source.strip()!=row[2].strip():
            value.append(source.strip())
        values.pop(key,None)
        values[key]=value
    modify_mapping(corrections_path(job,track),apply)


def corrected_rows(job, track, rows):
    edits = read_json(corrections_path(job, track)) or {}
    if not edits:
        return list(rows)
    by_text = {}
    for key, value in edits.items():
        if isinstance(value,list) and len(value)>=3:
            by_text.setdefault(key.partition(':')[0], []).append(value)
    result = []
    for start, end, original, translation in rows:
        key = correction_key((start, end, original))
        for value in reversed(by_text.get(key, [])):
            left,right,text=value[:3]
            if left < round(end * 1000) and right > round(start * 1000):
                if isinstance(text,str) and text.strip():
                    translation = text
                if len(value)>3 and isinstance(value[3],str) and value[3].strip():
                    original = value[3]
                break
        result.append((start, end, original, translation))
    return result


def context_bounds(job, start, end, duration, track, window):
    """Include the nearest contiguous turns on either side of the selected clip."""
    lo, hi = max(0, start - 18000), min(duration, end + 14000)
    lines = set()
    if track == 0:
        for index in range(max(0, lo // window - 1), hi // window + 2):
            cached = read_json(job / f'audio-{index:03d}.json') or {}
            lines.update((round(a * 1000), round(b * 1000)) for a, b, _ in cached.get('lines', [])
                         if a * 1000 < hi and b * 1000 > lo)
    if not lines:
        return max(0, start - 6000), min(duration, end + 6000)
    left, right = start, end
    for a, b in sorted(((a,b) for a,b in lines if a < start), reverse=True)[:3]:
        if left - b > 3000 or a < lo:
            break
        left = a
    for a, b in sorted((a,b) for a,b in lines if b > end)[:3]:
        if a - right > 3000 or b > hi:
            break
        right = b
    return left, right

