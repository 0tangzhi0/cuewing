from PySide6.QtCore import QLockFile

from cut_plan import validated_ranges
from storage import read_json, write_json


REVIEW_STATES = {'pending': '待审', 'keep': '保留', 'context': '待补前文', 'skip': '跳过'}
REVIEW_POINTS = {'setup': '铺垫', 'highlight': '看点', 'reaction': '回应'}


def clip_bounds(clip):
    return round(clip['start'] * 1000), round(clip['end'] * 1000)


def clip_id(clip):
    if clip.get('review_id'):
        return clip['review_id']
    start, end = clip_bounds(clip)
    return f'{clip["category"]}:{start}:{end}'


class ReviewStore:
    def __init__(self, job):
        self.job = job
        self.path = job.parent.parent / 'drafts' / f'{job.name}.json'
        self.entries = self.read()
        self.activity_path = self.path.with_name(self.path.stem + '-activity.json')
        self.activity = read_json(self.activity_path) or {}

    def viewed(self, clip):
        from editorial import update_mapping
        key = clip_id(clip)
        if key not in self.activity:
            update_mapping(self.activity_path, {key: True})
            self.activity[key] = True

    def read(self):
        records = read_json(self.path)
        return records if isinstance(records, dict) else {}

    def merged_clips(self, clips):
        live_ids = {clip_id(clip) for clip in clips}
        live = []
        for clip in clips:
            saved = self.entries.get(clip_id(clip), {}).get('clip', {})
            live.append(saved if saved.get('manual') else clip)
        live.extend(entry['clip'] for key, entry in self.entries.items() if key not in live_ids)
        return [self.with_category(clip) for clip in live]

    def with_category(self, clip):
        key = clip_id(clip)
        override = self.entries.get(key, {}).get('category_override')
        return {**clip, 'category':override, 'review_id':key} if override else clip

    def batch_clips(self, clips):
        """Apply editorial decisions before building the automatic export queue."""
        merged = self.merged_clips(clips)
        kept = [(clip, self.effective_clip(clip)) for clip in merged if self.state(clip) == 'keep']
        result = [{**effective, 'review_id': clip_id(clip)} for clip, effective in kept]
        live_ids = {clip_id(c) for c in clips}
        for clip in merged:
            if clip_id(clip) not in live_ids or self.state(clip) != 'pending' or clip.get('reserve'):
                continue
            effective = self.effective_clip(clip)
            start, end = clip_bounds(effective)
            covered = any(clip['category'] == other['category'] and
                          any(a <= start and end <= b for a, b in other.get('ranges') or [clip_bounds(other)])
                          for _, other in kept)
            if not covered:
                result.append({**effective, 'review_id': clip_id(clip)})
        return result

    def state(self, clip):
        return self.entries.get(clip_id(clip), {}).get('state', 'pending')

    def bounds(self, clip):
        draft = self.entries.get(clip_id(clip), {}).get('bounds')
        return tuple(draft) if draft else clip_bounds(clip)

    def effective_clip(self, clip):
        start, end = self.bounds(clip)
        result = {**self.with_category(clip), 'start': start / 1000, 'end': end / 1000}
        parts = self.entries.get(clip_id(clip), {}).get('ranges')
        if parts:
            result['ranges'] = parts
        return result

    def save(self, clip, *, state=None, bounds=None, ranges=None, category=None, expected_state=None):
        if category is not None and category not in ('song','chat','game'):
            raise ValueError('未知片段类型。')
        if ranges is not None:
            ranges = validated_ranges(ranges)
            bounds = (ranges[0][0], ranges[-1][1])
        if state is not None and state not in REVIEW_STATES:
            raise ValueError('无效的审片状态。')
        if bounds is not None and not 0 <= bounds[0] < bounds[1]:
            raise ValueError('起点需早于终点。')
        def update(entries):
            key = clip_id(clip)
            entry = entries.get(key, {})
            if expected_state is not None and entry.get('state','pending') != expected_state:
                raise ValueError('这条切片的审片状态已在其他窗口改变。')
            saved_clip = entry.get('clip', clip) if clip.get('review_id') or entry.get('clip', {}).get('manual') else clip
            override = entry.get('category_override') if category is None else category
            if override == saved_clip['category']:
                override = None
            next_state = state if state is not None else entry.get('state', 'pending')
            next_bounds = tuple(bounds or entry.get('bounds', clip_bounds(clip)))
            parts = ranges if ranges is not None else entry.get('ranges', [])
            if ranges is None and bounds and parts:
                left, right = bounds
                parts = [(max(a, left), min(b, right)) for a,b in parts if a < right and b > left]
                if parts:
                    parts[0] = (left, parts[0][1])
                    parts[-1] = (parts[-1][0], right)
            if next_state == 'pending' and next_bounds == clip_bounds(clip) and len(parts) <= 1 and not saved_clip.get('manual') and not override:
                entries.pop(key, None)
            else:
                entries[key] = {'clip': saved_clip, 'state': next_state, 'bounds': next_bounds}
                if override:
                    entries[key]['category_override'] = override
                if len(parts) > 1:
                    entries[key]['ranges'] = parts
        self.modify(update)

    def split_song(self, clip, at, names):
        start, end = self.bounds(clip)
        if len(names) != 2 or not all(name.strip() for name in names):
            raise ValueError('请填写两首歌的标题。')
        if clip['category'] != 'song' or not start < at < end:
            raise ValueError('分割点必须在歌回片段内。')
        def update(entries):
            for (left, right), title in zip(((start, at), (at, end)), names):
                source_parts = entries.get(clip_id(clip), {}).get('ranges') or [(start, end)]
                parts = [(max(a,left),min(b,right)) for a,b in source_parts if a < right and b > left]
                if not parts:
                    raise ValueError('分割点两侧都需要有保留的演唱区间。')
                left, right = parts[0][0], parts[-1][1]
                child = {**clip, 'start': left/1000, 'end': right/1000, 'title': title, 'manual': True}
                child.pop('review_id', None)
                if clip_id(child) in entries:
                    raise ValueError('该范围已经有审片草稿。')
                record = {'clip': child, 'bounds': [left,right], 'state':'keep'}
                if len(parts) > 1:
                    record['ranges'] = parts
                entries[clip_id(child)] = record
            original = entries.setdefault(clip_id(clip), {'clip':clip, 'bounds':[start,end]})
            original['state'] = 'skip'
        self.modify(update)

    def modify(self, update):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        lock = QLockFile(str(self.path) + '.lock')
        if not lock.tryLock(100):
            raise OSError('草稿正在另一个窗口保存，请重试。')
        try:
            entries = self.read()
            update(entries)
            write_json(self.path, entries)
            self.entries = entries
        finally:
            lock.unlock()
