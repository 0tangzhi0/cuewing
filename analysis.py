import hashlib
import json
import logging
import math
import re
import unicodedata
from contextlib import ExitStack
from pathlib import Path

from PySide6.QtCore import QLockFile

from audience import viewer_guidance
from inference import LocalAnalyzer, ModelResponseError
from media import (AUDIO_STEP, Transcriber, audio_features, contact_sheet, load_audio_tagger, probe,
                   read_audio, timestamp, motion_peaks, event_moments)
from storage import DATA, job_directory, read_json, write_json
from story_cut import suggest_callback_cut


WINDOW = 4 * 60
CONTEXT = 75
SELECTION_VERSION = 6
CONTEXT_VERSION = 13
RESULT_VERSION = 22
EDITOR_VERSION = 15
MIN_HIGHLIGHT_STRENGTH = 4
LEAD_CONTEXT = 38
TAIL_CONTEXT = 20
CATEGORIES = {'song': '歌回', 'chat': '精彩闲聊', 'game': '搞笑游戏'}
CLIP_SCHEMA = {'type': 'object', 'properties': {'clips': {'type': 'array', 'maxItems': 3, 'items': {
    'type': 'object', 'properties': {'start': {'type': 'integer'}, 'end': {'type': 'integer'},
    'category': {'type': 'string', 'enum': ['chat', 'game']}, 'title': {'type': 'string'},
    'summary': {'type': 'string'}, 'hook': {'type': 'string'},
    'basis': {'type': 'string', 'enum': ['transcript', 'frames', 'both']},
    'strength': {'type': 'integer', 'minimum': 1, 'maximum': 5}},
    'required': ['start', 'end', 'category', 'basis', 'strength'],
    'additionalProperties': False}}}, 'required': ['clips'], 'additionalProperties': False}
SONG_SCHEMA = {'type': 'object', 'properties': {'name': {'type': 'string'}},
               'required': ['name'], 'additionalProperties': False}
REVIEW_SCHEMA = {'type': 'object', 'properties': {
    'kind': {'type': 'string', 'enum': ['chat', 'game', 'none']},
    'first': {'type': 'integer'}, 'last': {'type': 'integer'},
    'strength': {'type': 'integer', 'minimum': 1, 'maximum': 5}},
    'required': ['kind', 'first', 'last', 'strength'], 'additionalProperties': False}
CHECK_SCHEMA = {'type': 'object', 'properties': {
    'kind': {'type': 'string', 'enum': ['玩笑', '反转', '故事', '游戏动作', '日常']},
    'first': {'type': 'integer'}, 'last': {'type': 'integer'}},
    'required': ['kind', 'first', 'last'], 'additionalProperties': False}
ANCHOR_SCHEMA = {'type': 'object', 'properties': {'line': {'type': 'integer'}, 'translation': {'type': 'string'}},
                 'required': ['line', 'translation'], 'additionalProperties': False}
CLAIM_SCHEMA = {'type': 'object', 'properties': {'reason': {'type': 'string'},
                'verdict': {'type': 'string','enum':['有依据','无依据']}},
                'required': ['reason','verdict'], 'additionalProperties': False}
DESCRIPTION_SCHEMA = {'type': 'object', 'properties': {
    'title': {'type': 'string'}, 'summary': {'type': 'string'}, 'hook': {'type': 'string'}},
    'required': ['title', 'summary', 'hook'], 'additionalProperties': False}
EDITOR_SCHEMA = {'type': 'object', 'properties': {
    'decision': {'type': 'string', 'enum': ['ordinary', 'unclear', 'highlight']}},
    'required': ['decision'], 'additionalProperties': False}
HYPE = re.compile(r'全场|笑翻|笑疯|爆笑|炸裂|笑点(?:爆棚|拉满)|引发热议|全程高能|一脸懵|观众(?:纷纷|笑)')
HAN = re.compile(r'[\u3400-\u9fff]')
OPEN_LINE = re.compile(r'(?:[,，…]|\.\.\.|\b(?:i|you|we|they|he|she|and|or|but|because|that|to|if|the|a|an))$',
                       re.IGNORECASE)
CHAT_RESET = re.compile(r"^(?:(?:yes[,]?\s+)?i (?:do )?remember you\b|"
                        r"(?:thanks|thank you) for (?:the |your )?(?:sub|resub|raid|donation|gifted sub)\b|"
                        r"moving on\b|anyway[,]?\s+i(?:'m| am) (?:going to|gonna) be right back\b)",
                        re.IGNORECASE)


class Paused(Exception):
    pass


def song_ranges(cues):
    vocal = [i for i, cue in enumerate(cues) if cue['singing'] >= 0.52 or
             (cue['singing'] >= 0.31 and cue['music'] >= 0.24 and cue['speech'] < 0.86)]
    groups = []
    for i in vocal:
        if (groups and cues[i]['start'] - cues[groups[-1][-1]]['end'] <= 12 and
                not any(c['speech'] >= 0.65 and c['singing'] < 0.15
                        for c in cues[groups[-1][-1] + 1:i])):
            groups[-1].append(i)
        else:
            groups.append([i])

    songs = []
    for group in groups:
        left, right = group[0], group[-1]
        if len(group) < 4 or len(group) / (right - left + 1) < 0.48:
            continue
        # Include a short instrumental lead-in and tail if the surrounding audio supports it.
        for i in range(left - 1, max(-1, left - 3), -1):
            if cues[i]['music'] < 0.52 or cues[i]['speech'] > 0.52:
                break
            left = i
        for i in range(right + 1, min(len(cues), right + 3)):
            if cues[i]['music'] < 0.52 or cues[i]['speech'] > 0.52:
                break
            right = i
        start, end = cues[left]['start'], cues[right]['end']
        if songs and start < songs[-1][1]:
            middle = (start + songs[-1][1]) // 2
            songs[-1][1] = middle
            start = middle
        songs.append([start, end])
    return songs


def intersects(a_start, a_end, b_start, b_end):
    return max(0, min(a_end, b_end) - max(a_start, b_start))


RETRY_LATER = object()


def selection_step(cache, deferred, operation, *args):
    try:
        return operation(*args)
    except ModelResponseError as error:
        if deferred is None:
            raise
        deferred.add(cache.name)
        logging.warning('Selection step deferred (%s): %s', cache.name, error)
        return RETRY_LATER


def ask_optional(ask, prompt, schema, picture=None):
    try:
        return ask(prompt, schema, picture) if picture is not None else ask(prompt, schema)
    except ModelResponseError as error:
        logging.warning('Skipping incomplete analysis response: %s', error)
        return None


def selection_prompt(lines, cues, image_times, songs, lo, hi, start, end):
    reactions = [[cue['start'], cue['end'], '笑声' if cue['laughter'] >= 0.34 else '强烈反应']
                 for cue in cues if cue['laughter'] >= 0.34 or cue['reaction'] >= 0.44]
    transcript = '\n'.join(f'{a:7.1f}–{b:7.1f} {line}' for a, b, line in lines)
    return f'''找出最多三个可单独观看的直播片段。聊天里的故事、问答和反差用 chat；发生在游戏中的具体操作与反应用 game。
{viewer_guidance(transcript)}
从第一个相关的铺垫或动作选到最后一句反应结束。所有时间用原文件的秒数，范围是 {lo} 到 {hi}，中点在 {start} 到 {end}（不含）。
有连贯的转写时优先按转写判断，截图补充画面信息。反问和调侃属于反应，不能当作真实的胜负或行为。
basis 按实际依据用 transcript、frames 或 both。没有明确看点时直接返回空列表。
只在依据为 frames 时尝试填写中文 title、summary 和 hook，描述画面中可以直接确认的内容。
已识别的歌回 {json.dumps(songs)} 会另外输出。不要把唱歌、跟唱或歌词当作闲聊。
截图时间（秒）{json.dumps(image_times)}
可能的音频反应（仅作提示）{json.dumps(reactions, ensure_ascii=False)}
按时间标注的转写素材如下
{transcript}'''


def validate_selections(response, lines, image_times, songs, lo, hi, start, end):
    results = []
    for item in response.get('clips', []):
        first, last = max(lo, item['start']), min(hi, item['end'])
        duration = last - first
        if not (start <= (first + last) / 2 < end and 2 <= duration <= 185
                and item['strength'] >= MIN_HIGHLIGHT_STRENGTH):
            continue
        if any(intersects(first, last, a, b) >= duration * 0.45 for a, b in songs):
            continue
        if duration < 18:
            # Keep the lead-in and reaction when the model points to the punchline alone.
            before = max((b for _, b in songs if b <= first), default=lo)
            after = min((a for a, _ in songs if a >= last), default=hi)
            first, last = max(lo, before, first - 18), min(hi, after, last + 8)
        if last - first < 8:
            continue
        speech = any(intersects(first, last, a, b) > 0 for a, b, _ in lines)
        visual = any(first <= when <= last for when in image_times)
        category, basis = item['category'], item['basis']
        if (category not in ('chat', 'game') or (category == 'chat' and not speech) or
                (basis in ('transcript', 'both') and not speech) or
                (basis in ('frames', 'both') and not visual)):
            continue
        clip = {'start': first, 'end': last, 'category': category, 'basis': basis, 'strength': item['strength']}
        if basis == 'frames':
            clip.update({field: item[field] for field in ('title', 'summary', 'hook') if field in item})
        results.append(clip)
    return results


def recommendation_order(clip):
    vision_only = clip.get('basis') == 'frames'
    return bool(clip.get('reserve') or vision_only), vision_only, -clip.get('strength', 3), bool(clip.get('candidate')), clip['start']


def remaining_clips(clips):
    kept = []
    for clip in sorted(clips, key=recommendation_order):
        if any(intersects(clip['start'], clip['end'], other['start'], other['end']) /
               min(clip['end'] - clip['start'], other['end'] - other['start']) >= 0.55
               for other in kept):
            continue
        kept.append(clip)
    return kept


def recommended_and_reserves(clips, limit):
    """Keep every approved clip. Spread ties across the replay before choosing the shortlist."""
    visual = [{**clip,'reserve':True,'visual_review':True} for clip in clips if clip.get('basis') == 'frames']
    ordered = sorted((clip for clip in clips if clip.get('basis') != 'frames'), key=recommendation_order)
    chosen = []
    while ordered and len(chosen) < limit:
        best = recommendation_order(ordered[0])[:-1]
        tied = [clip for clip in ordered if recommendation_order(clip)[:-1] == best]
        if chosen and len(tied) > 1:
            def distance(clip):
                middle = (clip['start'] + clip['end']) / 2
                return min(abs(middle - (c['start'] + c['end']) / 2) for c in chosen)
            pick = max(tied, key=distance)
        else:
            pick = tied[0]
        chosen.append(pick)
        ordered.remove(pick)
    return chosen + [{**clip, 'reserve': True} for clip in ordered] + visual


def result_path(job, mode):
    if mode not in ('full', 'speech'):
        raise ValueError('无法识别筛选方式。')
    return job / ('result.json' if mode == 'full' else 'result-speech.json')


def verified_path(job, mode):
    return job / f'verified-progress-{mode}-v{RESULT_VERSION}.json'


def completed_result(job, mode='full'):
    result = read_json(result_path(job, mode))
    if result is not None and result.get('version') == RESULT_VERSION and not result.get('retry_pending'):
        return result
    return None


def review_window(ask, lines, songs, duration):
    spoken = [(start, end, text) for start, end, text in lines if 0 <= start < end <= duration
              and end - start <= 30 and text.strip()
              and not any(intersects(start, end, a, b) >= (end - start) * 0.5 for a, b in songs)]
    if not spoken:
        return None
    transcript = '\n'.join(f'{index}: {text}' for index, (_, _, text) in enumerate(spoken, 1))
    prompt = f'''从这段直播转写里挑一个可独立回看的候选。
{viewer_guidance(transcript)}
first 和 last 是转写的起止行号。选连贯的几句，从必要的铺垫到回答或反应；不要拼接不同话题。
kind 为 chat（闲聊、故事或问答）或 game（描述游戏里的具体事件）。没有足够清楚的看点就用 none。同一行已包含完整铺垫和回应时，first 和 last 可以相同。
只有讨论到热门作品、语气激烈或普通游戏进度的素材，不足以构成候选。
以下是转写素材，共 {len(spoken)} 行：
{transcript}'''
    item = ask(prompt, REVIEW_SCHEMA)
    first, last = item['first'], item['last']
    if (item['kind'] not in ('chat', 'game') or not 1 <= first <= last <= len(spoken)
            or item['strength'] < MIN_HIGHLIGHT_STRENGTH):
        return None
    start, end = spoken[first - 1][0], spoken[last - 1][1]
    selected = spoken[first - 1:last]
    if not 8 <= end - start <= 150 or any(intersects(start, end, a, b) > 4 for a, b in songs):
        return None
    if any(next_line[0] - line[1] > 18 for line, next_line in zip(selected, selected[1:])):
        return None
    return {'start': round(max(0, start - 0.35), 2), 'end': round(min(duration, end + 0.45), 2),
            'category': item['kind'], 'basis': 'transcript', 'strength': item['strength'], 'candidate': True}


def review_candidates(job, duration, songs, ask, status, check, covered=(), deferred=None):
    expected = range(0, math.ceil(duration), WINDOW)
    covered_windows = {int((c['start']+c['end'])/2)//WINDOW for c in covered if c.get('basis') != 'frames'}
    sources = [job / f'audio-{index:03d}.json' for index in range(len(expected)) if index not in covered_windows]
    sources = [source for source in sources if source.is_file()]
    candidates = []
    for index, source in enumerate(sources):
        check()
        status(f'补查可回看的片段 · {index + 1}/{len(sources)}', 94 + 5 * index // len(sources))
        cache = job / f'review-{source.stem.removeprefix("audio-")}-v{SELECTION_VERSION}.json'
        reviewed = read_json(cache)
        if reviewed is None:
            evidence = read_json(source)
            if evidence is None:
                continue
            candidate = selection_step(cache, deferred, review_window, ask, evidence['lines'], songs, duration)
            if candidate is RETRY_LATER:
                continue
            reviewed = [candidate] if candidate else []
            write_json(cache, reviewed)
        candidates.extend(reviewed)
    return remaining_clips(candidates)


def spoken_lines(clip, lines):
    return [line for line in lines if 0 < line[1] - line[0] <= 45
            and intersects(clip['start'], clip['end'], line[0], line[1]) > 0]


def clip_cache_key(clip):
    return hashlib.sha256(json.dumps(clip, sort_keys=True).encode('utf-8')).hexdigest()[:20]


def verify_dialogue(clip, lines, songs, duration, ask):
    before = max((end for _, end in songs if end <= clip['start']), default=0)
    after = min((start for start, _ in songs if start >= clip['end']), default=duration)
    left = max(before, clip['start'] - LEAD_CONTEXT)
    right = min(after, clip['end'] + TAIL_CONTEXT)
    excerpt = [line for line in lines if 0 < line[1] - line[0] <= 45
               and left <= line[0] < line[1] <= right and line[2].strip()]
    in_candidate = [bool(intersects(clip['start'], clip['end'], start, end))
                    for start, end, _ in excerpt]
    if not any(in_candidate):
        return None
    transcript = '\n'.join(f'{number}. {"[候选] " if marked else ""}{line[2]}'
                           for number, (line, marked) in enumerate(zip(excerpt, in_candidate), 1))
    item = ask(f'''下面是一段直播的连续转写。中间带「候选」的是初选片段，两边的原话可以加进来。把它剪成一条观众不用看之前直播也能听懂的短视频。
从能说明人物在做什么或为什么这么说的第一句开始，保留问答、反差和结果。尤其要看候选末尾之后有没有接着回答、自己推翻刚说的话，或把半句话讲完。有的话把这些句子一起保留。换了话题就停。片段必须包含候选里至少一句，优先把同一件事交代清楚。
first 和 last 返回剪辑的首末行号。kind 为 玩笑、反转、故事、游戏动作、日常。如果只是在报进度或完全没有可回看的事件，用日常，行号填 0。
{transcript}''', CHECK_SCHEMA)
    if item['kind'] == '日常':
        return None
    first, last = item['first'], item['last']
    if not 1 <= first <= last <= len(excerpt) or not any(in_candidate[first - 1:last]):
        return None
    # A transcriber can put the rest of a sentence on the next line, including across a window boundary.
    while last < len(excerpt) and last < item['last'] + 2:
        _, current_end, current_text = excerpt[last - 1]
        next_start, next_end, _ = excerpt[last]
        if (not OPEN_LINE.search(current_text.strip()) or next_start - current_end > 2.5
                or next_end - excerpt[first - 1][0] > 185
                or any(intersects(current_end, next_end, a, b) > 0 for a, b in songs)):
            break
        last += 1
    selected = excerpt[first - 1:last]
    start, end = selected[0][0], max(line[1] for line in selected)
    if not 7 <= end - start <= 185 or any(intersects(start, end, a, b) > 4 for a, b in songs):
        return None
    if any(next_line[0] - line[1] > 18 for line, next_line in zip(selected, selected[1:])):
        return None

    before = max((b for _, b in songs if b <= start), default=before)
    after = min((a for a, _ in songs if a >= end), default=after)
    # A game reaction can start after its action, so retain a little lead-in when available.
    lead = 0.35
    if clip['category'] == 'game':
        previous_end = max((line[1] for line in excerpt[:first - 1]), default=before)
        lead = min(2.5, max(0.35, start - previous_end))
    return {**clip, 'start': round(max(before, start - lead), 2),
            'end': round(min(after, end + 0.45), 2)}


def trim_context_tail(candidate, verified, lines):
    if verified['end'] <= candidate['end']:
        return verified
    previous_end = None
    for start, end, text in spoken_lines(verified, lines):
        if previous_end is not None and start >= candidate['end']:
            gap = start - previous_end
            if gap > 7.5 or (gap >= 2 and CHAT_RESET.match(text.strip())):
                return {**verified, 'end': round(min(start, previous_end + 0.45), 2)}
        previous_end = max(end, previous_end) if previous_end is not None else end
    return verified


def verify_recommendations(job, clips, lines, songs, duration, ask, status, check, deferred=None):
    checked = [clip for clip in clips if clip['basis'] == 'frames']
    with_dialogue = [clip for clip in clips if clip['basis'] != 'frames']
    for index, clip in enumerate(with_dialogue):
        check()
        status(f'核对片段前后文 · {index + 1}/{len(with_dialogue)}', 98)
        cache = job / f'checked-{clip_cache_key(clip)}-v{CONTEXT_VERSION}.json'
        saved = read_json(cache)
        if saved is None:
            item = selection_step(cache, deferred, verify_dialogue, clip, lines, songs, duration, ask)
            if item is RETRY_LATER:
                continue
            saved = [item] if item else []
            write_json(cache, saved)
        for verified in saved:
            bounded = trim_context_tail(clip, verified, lines)
            if bounded['end'] - bounded['start'] >= 7:
                checked.append(bounded)
    return remaining_clips(checked)


def select_candidates(job, clips, lines, limit, ask, status, check, deferred=None):
    selected = []
    for index, clip in enumerate(clips, 1):
        check()
        status(f'复核候选能否独立观看 · {index}/{len(clips)}', 99)
        cache = job / f'editor-{clip_cache_key(clip)}-v{EDITOR_VERSION}.json'
        item = read_json(cache)
        if item is None:
            transcript = '\n'.join(text for _, _, text in spoken_lines(clip, lines))
            item = selection_step(cache, deferred, ask, f'''Review this edited clip as a new viewer. Classify what the spoken lines actually show. Choose ordinary for routine progress, tweaking settings, shoutouts, offhand remarks or plans, even if energetic. Choose unclear if the opening is only a reaction to an unseen event, the viewer cannot tell what the speakers are reacting to, or the cut stops before the answer or result. Choose highlight for a clear punchline, ironic comeback, relatable short story with a payoff, or an unexpected concrete action and reaction. Changing subjects isn't a twist.
Examples:
“I clicked the mic setting. I need to lower it. Okay, that's better.” -> ordinary.
“I didn't steal the chips. I rescued them from the plate.” -> highlight.
“I'm definitely the chef. That's exactly what the impostor said yesterday.” -> highlight.
“That's so wild! Can you believe him? Okay, next.” -> unclear.
Read only the following transcript and label it:
{transcript}''', EDITOR_SCHEMA)
            if item is RETRY_LATER:
                continue
            write_json(cache, item)
        if item['decision'] == 'highlight':
            selected.append(clip)
    return sorted(selected, key=recommendation_order)[:limit]


def apply_description(clip, description):
    fields = {}
    for name, limit in (('title', 100), ('summary', 400), ('hook', 120)):
        value = description.get(name)
        if isinstance(value, str):
            value = value.strip()
            if HAN.search(value) and not HYPE.search(value):
                fields[name] = value[:limit]
    title = f'{CATEGORIES[clip["category"]]} {timestamp(clip["start"])}'
    summary = '中文简介暂缺，可按时间回看原片。'
    return {**clip, 'title': title, 'summary': summary, 'hook': '', **fields}


def describe_clips(clips, lines, ask, status, check, job=None):
    described = []
    unavailable = False
    for index, clip in enumerate(clips, 1):
        check()
        status(f'整理中文简介 · {index}/{len(clips)}', 99)
        description = clip if clip['basis'] == 'frames' else {}
        spoken = '\n'.join(text for _, _, text in spoken_lines(clip, lines)) if clip['basis'] != 'frames' else ''
        cache = None
        if job and spoken:
            fingerprint = hashlib.sha256(spoken.encode('utf8')).hexdigest()[:24]
            cache = job / f'description-{fingerprint}-v3.json'
            description = read_json(cache) or {}
        if spoken and not description and not unavailable:
            try:
                description = ask(f'''你在给直播原话做中文编辑。选出能独立听懂的一件事，只围绕它写三项。title 用 8 至 26 字，写清具体对象和一件原话中发生的事，优先意译主播一句有信息的原话。summary 用一两句说明主播说了什么，出现称呼争论时保留称呼差异。hook 写简短转折，证据不足写空。一个人连续说话时，不另造观众或其他说话人。相邻句可能在说不同事情，不要擅自连成因果。\n{spoken}''', DESCRIPTION_SCHEMA)
                if cache and isinstance(description, dict) and isinstance(description.get('title'), str) and HAN.search(description['title']):
                    write_json(cache, description)
            except ModelResponseError as error:
                logging.warning('Highlight kept without a description: %s', error)
            except (OSError, RuntimeError) as error:
                logging.warning('Highlight descriptions unavailable: %s', error)
                unavailable = True
        described.append(apply_description(clip, description if isinstance(description, dict) else {}))
    return described


def copy_anchor(item, spoken, ask):
    line = item.get('line')
    translation = item.get('translation')
    if type(line) is int and 1 <= line <= len(spoken) and isinstance(translation,str) and HAN.search(translation):
        text = spoken[line-1][2]
        if len(spoken) == 1 or len(set(re.findall(r"[\w']+", text.casefold()))) > 2:
            return line, ' '.join(translation.split())
    # Some models return a time in seconds instead of the requested row number.
    # Choose a complete, informative line locally and request only its translation.
    def score(row):
        words = re.findall(r"[\w']+", row[2].casefold())
        return min(len(set(words)),12) - max(0,len(words)-24)/4 - int(bool(OPEN_LINE.search(row[2].strip()))) * 3
    index = max(range(len(spoken)), key=lambda i:score(spoken[i]))
    schema = {'type':'object','properties':{'translation':{'type':'string'}},'required':['translation']}
    answer = ask('只把这一句主播原话译成忠实、自然的简体中文，保留人称和昵称。\n'+spoken[index][2], schema)
    translated = answer.get('translation') if isinstance(answer,dict) else None
    return (index+1,' '.join(translated.split())) if isinstance(translated,str) and HAN.search(translated) else (0,'')


def audit_copy(clip, lines, ask, cache_dir):
    if clip['basis'] == 'frames':
        return clip
    spoken = spoken_lines(clip, lines)
    if not spoken:
        return {**clip, 'copy_needs_review': True}
    material = '\n'.join(f'{i}. {row[2]}' for i,row in enumerate(spoken,1))
    copy = json.dumps({k:clip[k] for k in ('title','summary')}, ensure_ascii=False)
    digest = hashlib.sha256((material+'\n'+copy).encode()).hexdigest()[:24]
    path = cache_dir / f'copy-audit-{digest}-v2.json'
    item = read_json(path)
    if item is None:
        prompt = ('从编号原话中选一句，单独听也能知道在说什么，优先有具体事物、动作或意外回答的一句。'
                  '保留原话的人称和昵称，译成自然中文。尽量避开只剩代词、重复感叹或半句话的行。'
                  'line 填原行号，translation 只填这一行译文。\n' + material)
        try:
            anchor = ask(prompt, ANCHOR_SCHEMA)
            item = dict(anchor) if isinstance(anchor, dict) else {}
            for field in ('title', 'summary'):
                claim = clip[field]
                verdict = ask(f'''原文是主播的英语原话。判断中文文案是否符合原文。简短标题和正常意译可以有依据。
先用一句话说明具体的说法与原文的关系，再做判断。虚构的观众行为、因果或结局属于无依据。
原文：
{material}
要判断的文案：
{claim}''', CLAIM_SCHEMA)
                if not isinstance(verdict, dict) or verdict.get('verdict') not in ('有依据','无依据'):
                    return {**clip, 'copy_needs_review': True}
                item[field+'_supported'] = verdict['verdict'] == '有依据'
                item[field+'_reason'] = str(verdict.get('reason','')).strip()[:240]
        except (ModelResponseError, RuntimeError, OSError) as error:
            logging.warning('Copy audit unavailable: %s', error)
            return {**clip, 'copy_needs_review': True}
    if not isinstance(item, dict) or any(type(item.get(field)) is not bool for field in ('title_supported','summary_supported')):
        return {**clip, 'copy_needs_review': True}
    try:
        line, translated = copy_anchor(item, spoken, ask)
    except (ModelResponseError, RuntimeError, OSError) as error:
        logging.warning('Source quote unavailable: %s', error)
        line, translated = 0, ''
    result = dict(clip)
    if line:
        a,b,original = spoken[line-1]
        result['title_evidence'] = {'start':round(a*1000),'end':round(b*1000),'original':original,'translation':translated}
        if not path.exists() or line!=item.get('line') or translated!=item.get('translation'):
            write_json(path, {**item,'line':line,'translation':translated})
    else:
        result['copy_needs_review'] = True
    if item.get('title_supported') is not True:
        # Pull the replacement from one identifiable source line. Keep longer quotes in the evidence panel.
        clauses = [s.strip() for s in re.split(r'(?<=[。！？；])',translated) if s.strip()]
        quote = next((s for s in clauses if 4 <= len(s) <= 40), '')
        result['draft_title'] = clip['title']
        result['title_check'] = item.get('title_reason', '')
        result['title'] = quote or f'{CATEGORIES[clip["category"]]} {timestamp(clip["start"])}'
        result['copy_needs_review'] = True
    if item.get('summary_supported') is not True:
        result['draft_summary'] = clip['summary']
        result['summary_check'] = item.get('summary_reason', '')
        result['summary'] = ('片段原话译文：' + translated) if translated else '简介待核对，可试听原片后填写。'
        result['copy_needs_review'] = True
    result['hook'] = translated
    return result


def song_clip(start, end, name=''):
    return {'start': start, 'end': end, 'category': 'song', 'title': name or '歌名待确认',
            'summary': '检测到连续人声演唱，起止可在原片核对。', 'basis': 'audio', 'strength': 3}


def confirmed_name(name, announcement):
    def normalize(text):
        return re.sub(r'[^\w]+', ' ', unicodedata.normalize('NFKC', text).casefold()).strip()

    title = normalize(name)
    evidence = normalize(' '.join(line[2] for line in announcement))
    return name if title and f' {title} ' in f' {evidence} ' else ''


def analyze(source, language, status, check, partial=None, *, mode='full'):
    source = Path(source)
    job = job_directory(source, language)
    job.mkdir(parents=True, exist_ok=True)
    whole_app_lock = QLockFile(str(DATA / 'analysis.lock'))
    whole_app_lock.setStaleLockTime(0)
    if not whole_app_lock.tryLock(0):
        raise RuntimeError('窗口中已有分析任务在运行。请等待当前任务完成或暂停。')
    try:
        return analyze_locked(source, language, status, check, job, partial, mode)
    finally:
        whole_app_lock.unlock()


def analyze_locked(source, language, status, check, job, partial, mode='full'):
    completed = completed_result(job, mode)
    if completed is not None:
        return completed
    duration, has_audio, has_video = probe(source)
    length = math.ceil(duration)
    windows = list(range(0, length, WINDOW))
    count = len(windows)
    lines, cues = [], []
    transcriber, tagger = None, None
    try:
        for index, start in enumerate(windows):
            check()
            end = min(start + WINDOW, length)
            evidence_file = job / f'audio-{index:03d}.json'
            evidence = read_json(evidence_file)
            if evidence is None and has_audio:
                status(f'识别语音和声音 · {index + 1}/{count}', 42 * index // count)
                offset = max(0, start - 8)
                audio = read_audio(source, offset, min(duration, end + 8), check)
                if transcriber is None:
                    transcriber = Transcriber(language, check, status)
                    check()
                    tagger = load_audio_tagger(check, status)
                    status(f'识别语音和声音 · {index + 1}/{count}', 42 * index // count)
                word_groups = {}
                evidence = {'lines': transcriber.lines(audio, offset, start, end, check, word_groups),
                            'word_groups': word_groups,
                            'cues': audio_features(tagger, audio, offset, start, end, check)}
                write_json(evidence_file, evidence)
            if evidence:
                lines.extend(evidence['lines'])
                cues.extend(evidence['cues'])
    finally:
        if transcriber is not None:
            transcriber.close()

    lines.sort(key=lambda line: (line[0], line[1]))
    songs = song_ranges(cues)
    if songs:
        provisional = [song_clip(start, min(end, duration)) for start, end in songs]
        write_json(job / 'detected-songs.json', provisional)
        if partial is not None:
            partial(provisional)
    clips, song_clips = [], []
    deferred = set()

    def select(ask):
        for index, start in enumerate(windows if mode == 'full' else ()):
            check()
            status(f'筛选闲聊和游戏片段 · {index + 1}/{count}', 42 + 52 * index // count)
            cache = job / f'clips-{index:03d}-v{SELECTION_VERSION}.json'
            cached = read_json(cache)
            if cached is not None:
                clips.extend(cached)
                continue
            end = min(start + WINDOW, length)
            lo, hi = max(0, start - CONTEXT), min(duration, end + CONTEXT)
            local_lines = [line for line in lines if intersects(lo, hi, line[0], line[1])]
            recent_cues = [cue for cue in cues if intersects(lo, hi, cue['start'], cue['end'])]
            local_songs = [song for song in songs if intersects(lo, hi, *song)]
            picture, image_times = None, []
            changes = []
            if has_video:
                spacing = 15 if end - start <= 120 else 24
                moments = list(range(start + spacing // 2, end, spacing)) or [(start + end) / 2]
                peaks = sorted((c for c in recent_cues if start <= c['start'] < end and
                                max(c['laughter'], c['reaction']) >= 0.4),
                               key=lambda c: max(c['laughter'], c['reaction']), reverse=True)
                anchors = []
                for cue in peaks:
                    if all(abs(anchor - cue['start']) >= 22 for anchor in anchors):
                        anchors.append(cue['start'])
                    if len(anchors) == 2:
                        break
                moments.extend(moment for anchor in anchors for moment in (anchor - 4, anchor + 4)
                               if lo <= moment < min(hi, duration))
                try:
                    changes = motion_peaks(source, start, min(end, duration), check)
                except (OSError, ValueError) as error:
                    logging.warning('Motion scan unavailable at %s: %s', start, error)
                for peak in changes:
                    moments.extend(event_moments(start, min(end, duration), peak))
                picture, image_times = contact_sheet(source, sorted(set(moments)), check)
            suggested = []
            if local_lines or image_times:
                prompt = selection_prompt(local_lines, recent_cues, image_times, local_songs, lo, hi, start, end)
                response = selection_step(cache, deferred, ask, prompt, CLIP_SCHEMA, picture)
                if response is RETRY_LATER:
                    continue
                suggested = validate_selections(response, local_lines, image_times, local_songs, lo, hi, start, end)
            for clip in suggested:
                if clip['category'] == 'game':
                    peak = next((p for p in changes if clip['start'] <= p <= clip['end']), None)
                    if peak is not None:
                        clip['visual_peak'] = peak
            write_json(cache, suggested)
            clips.extend(suggested)

        for index, (start, end) in enumerate(songs):
            check()
            status(f'整理歌回 · {index + 1}/{len(songs)}', 94 + 5 * index // len(songs))
            cache = job / f'song-{index:03d}.json'
            result = read_json(cache)
            if result is None:
                before = [line for line in lines if start - 35 <= line[1] <= start + AUDIO_STEP]
                after = [line for line in lines if end - AUDIO_STEP <= line[0] <= end + 20]
                name = ''
                if before or after:
                    prompt = ('只根据演唱前后主播明确口播的报幕识别歌名。只有明确说出歌名时才填 name，'
                              '其余填空字符串。歌词、猜测或聊天中提到了其他歌，均不足以确认。'
                              f'前置转写 {json.dumps(before, ensure_ascii=False)}\n'
                              f'后置转写 {json.dumps(after, ensure_ascii=False)}')
                    announcement = ask_optional(ask, prompt, SONG_SCHEMA)
                    if announcement is not None:
                        name = confirmed_name(announcement['name'].strip()[:100], before + after)
                result = song_clip(start, min(end, duration), name)
                write_json(cache, result)
            song_clips.append(result)

    if has_video or lines or songs:
        with ExitStack() as stack:
            engine = None

            def ask(prompt, schema, picture=None):
                nonlocal engine
                if engine is None or (picture and not engine.vision):
                    if engine is not None:
                        engine.close()
                    engine = stack.enter_context(LocalAnalyzer(check, status, bool(picture)))
                return engine.ask(prompt, schema, picture)

            select(ask)
            clips = verify_recommendations(job, remaining_clips(clips), lines, songs, duration, ask, status, check, deferred)
            clips = [clip for clip in clips if clip['basis'] == 'frames'] + select_candidates(
                job, [clip for clip in clips if clip['basis'] != 'frames'], lines, len(clips), ask, status, check, deferred)
            limit = max(1, math.ceil(duration / (12 * 60)))
            if lines:
                candidates = review_candidates(job, duration, songs, ask, status, check, covered=clips, deferred=deferred)
                reviewed = verify_recommendations(job, candidates, lines, songs, duration, ask, status, check, deferred)
                clips.extend(select_candidates(job, reviewed, lines, len(reviewed), ask, status, check, deferred))
            ranked = recommended_and_reserves(remaining_clips(clips), min(12, limit))
            if ranked:
                provisional = [apply_description(c, c) for c in ranked] + song_clips
                write_json(verified_path(job, mode), provisional)
                if partial is not None:
                    partial(provisional)
            clips = describe_clips(ranked, lines, ask, status, check, job)
            for i, clip in enumerate(clips):
                check()
                status(f'核对标题和原话 · {i+1}/{len(clips)}', 99)
                clips[i] = audit_copy(clip, lines, ask, job)
                suggestion = suggest_callback_cut(job, clip, lines, duration, WINDOW, songs, ask)
                if suggestion:
                    clips[i]['callback_cut'] = suggestion
    if job_directory(source, language) != job:
        raise RuntimeError('分析期间回放文件发生了变化。请重新选择完整文件。')
    result = {'version': RESULT_VERSION, 'mode': mode, 'duration': duration,
              'clips': sorted(clips + song_clips, key=lambda clip: (clip['start'], clip['end']))}
    if deferred:
        result['retry_pending'] = sorted(deferred)
    write_json(result_path(job, mode), result)
    return result
