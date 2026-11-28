"""Find nearby spoken callbacks in cached source transcripts for manual audition."""
import re
from collections import Counter

from storage import read_json


COMMON = frozenset("""a about actually again all am an and any are as at away back be because been but by can
cannot can't cause come could did didn't do does doesn't doing don't done down even everybody for from get
gets getting give go going gonna good got guys had has have having he he's her here hey hi him his how
i i'd i'll i'm i've if in into is isn't it it's its just kinda know let let's like literally look lot
make me mean more much my no not now of off oh okay on once one only or our out over people pretty
really right said same say saying see she she'd she'll she's should so some someone something sort
still stuff sure take tell than thank thanks that that's the their them then there there's these they
they're thing things think this those to too uh um up us very wanna want was way we we're well were
what what's when where which who why will with won't would yeah yes you you'd you'll you're you've your""".split())


def phrases(text):
    normalized = text.casefold().replace('’', "'")
    found = set()
    for clause in re.split(r'[,;.!?，；。！？]', normalized):
        tokens = re.findall(r"[a-z]+(?:'[a-z]+)?|[0-9]+", clause)
        for size in (2, 3, 4):
            for i in range(len(tokens) - size + 1):
                phrase = tokens[i:i+size]
                if (phrase[0] not in COMMON and phrase[-1] not in COMMON
                        and len(set(phrase) - COMMON) >= 2):
                    found.add(' '.join(phrase))
    return found


def source_callbacks(job, parts, duration_ms, window_ms, horizon_ms=120000):
    start, end = parts[0][0], parts[-1][1]
    limit = min(duration_ms, end+horizon_ms)
    rows = set()
    for index in range(max(0, start//window_ms-1), limit//window_ms+2):
        cached = read_json(job/f'audio-{index:03d}.json') or {}
        rows.update((round(a*1000),round(b*1000),text) for a,b,text in cached.get('lines', [])
                    if start < b*1000 and a*1000 < limit)
    rows = sorted(rows)
    seed = Counter()
    for a,b,text in rows:
        if any(min(b,right)-max(a,left) >= (b-a)/2 for left,right in parts):
            seed.update(phrases(text))
    scored = []
    for i,(a,b,text) in enumerate(rows):
        if a < end or b > limit or not 0 < b-a <= 18000:
            continue
        matches = phrases(text) & seed.keys()
        if not matches:
            continue
        phrase = max(matches, key=lambda p:(min(seed[p],4),len(p.split()),len(p),p))
        last = b
        if i+1 < len(rows):
            na,nb,nt = rows[i+1]
            if (0 <= na-b <= 1800 and nb-na <= 6000 and nb-a <= 18000 and nb <= limit
                    and not re.match(r'^(anyway|moving on|thank you for|thanks for)\b',nt,re.I)):
                last = nb
        scored.append((min(seed[phrase],4),len(matches),a,last,text,phrase))
    chosen=[]
    for _,_,a,b,text,phrase in sorted(scored,key=lambda v:(-v[0],-v[1],v[2])):
        if any(a < item['end']*1000 and b > item['start']*1000 for item in chosen):
            continue
        chosen.append({'start':a/1000, 'end':b/1000, 'title':text, 'phrase':phrase})
        if len(chosen) == 3:
            break
    return chosen

