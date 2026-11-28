"""Local publication copy and observations entered from the creator's dashboard."""
import csv
import hashlib
import io
import json
import math
from datetime import datetime

from editorial import update_mapping
from review import clip_id
from storage import read_json


def post_path(job, clip):
    key = clip.get('review_id') or clip_id(clip)
    digest = hashlib.sha256(key.encode('utf8')).hexdigest()[:20]
    return job.parent.parent / 'drafts' / f'{job.name}-posts' / (digest + '.json')


def publication_copy(job, clip):
    saved = read_json(post_path(job, clip)) or {}
    return {**clip, 'title': saved.get('title') or clip['title'],
            'summary': saved.get('summary', clip.get('summary', ''))}


def preview_excerpt(parts, length_ms, tail=False):
    left = length_ms
    result = []
    for a, b in (reversed(parts) if tail else parts):
        take = min(left, b-a)
        if take > 0:
            result.append((b-take,b) if tail else (a,a+take))
            left -= take
        if left <= 0:
            break
    return list(reversed(result)) if tail else result


def observations_path(job):
    return job.parent.parent / 'drafts' / 'publication-observations.json'


def observation_key(job, clip, platform, period, reference=''):
    identity = [job.name, clip_id(clip), platform, period]
    if reference.strip():
        identity.append(reference.strip())
    return json.dumps(identity, ensure_ascii=False)


OBSERVATION_PERIODS = ('发布后 24 小时', '发布后 7 天', '发布后 30 天')


def upload_history(records, job, clip, platform, reference):
    history = []
    for period in OBSERVATION_PERIODS:
        record = records.get(observation_key(job, clip, platform, period, reference))
        if record is not None:
            history.append(record)
    return history


def observations_csv(rows):
    buffer=io.StringIO(newline='')
    writer=csv.writer(buffer)
    writer.writerow(['平台','观察期','投稿标识','发布时标题','片长（秒）','播放量','平均观看（秒）','点击率（%）','完播率（%）','曝光量'])
    for row in rows:
        values = [row.get(k) for k in ('platform','period','reference','title','duration','views','watch_seconds','click_rate','completion','impressions')]
        writer.writerow(["'"+v if isinstance(v,str) and v.lstrip().startswith(('=','+','-','@')) else v for v in values])
    return buffer.getvalue()


def save_observation(job, clip, platform, period, views, watch_seconds, click_rate, duration, published_title=None, *, reference='', completion='', impressions=''):
    platform = platform.strip()
    if not platform.strip() or not period.strip() or not views.strip().isdecimal():
        raise ValueError('请填写平台和非负整数播放量。')
    if impressions.strip() and not impressions.strip().isdecimal():
        raise ValueError('曝光量需填写非负整数。')
    if not math.isfinite(duration) or duration <= 0:
        raise ValueError('发布片长需要大于零。')
    def optional(text, maximum=None):
        if not text.strip():
            return None
        try:
            value = float(text.strip().rstrip('%'))
        except ValueError:
            raise ValueError('时长和百分比需要填写数字。') from None
        if not math.isfinite(value) or value < 0 or (maximum is not None and value > maximum):
            raise ValueError('请检查时长和百分比范围。')
        return value
    key = observation_key(job, clip, platform, period, reference)
    row = {'platform': platform, 'period': period, 'reference':reference.strip(), 'completion':optional(completion,100), 'title': (published_title or '').strip() or publication_copy(job, clip)['title'],
           'duration': duration, 'views': int(views), 'impressions': int(impressions) if impressions.strip() else None, 'watch_seconds': optional(watch_seconds),
           'click_rate': optional(click_rate,100), 'updated': datetime.now().astimezone().isoformat(timespec='seconds')}
    update_mapping(observations_path(job), {key: row})

