"""Build an optional two-part listening draft using real lines from the same replay."""
import hashlib
import json
import logging
import re
from callbacks import phrases, source_callbacks
from inference import ModelResponseError
from storage import read_json, write_json


def context_for_phrase(rows, phrase):
    mentions=[i for i,row in enumerate(rows) if phrase in phrases(row[2])]
    if not mentions:
        return []
    first=last=mentions[0]
    if first:
        prior=rows[first-1]
        if rows[first][0]-prior[1] <= 2.5 and 0 < prior[1]-prior[0] <= 6 and len(prior[2].split())>=3:
            first-=1
    for index in mentions[1:]:
        if index-last>3 or rows[index][1]-rows[first][0]>34:
            break
        if any(follow[0]-row[1]>4 for row,follow in zip(rows[last:index],rows[last+1:index+1])):
            break
        last=index
    if last+1<len(rows):
        following=rows[last+1]
        if (following[0]-rows[last][1]<=1 and 0<following[1]-following[0]<=2.8
                and following[1]-rows[first][0]<=36 and not re.match(r'^(anyway|moving on)',following[2],re.I)):
            last+=1
    return rows[first:last+1]


def suggest_callback_cut(job, clip, lines, duration, window, songs, ask):
    if clip['category'] == 'song' or clip['basis'] == 'frames':
        return None
    a,b=round(clip['start']*1000),round(clip['end']*1000)
    originals=[row for row in lines if a <= round((row[0]+row[1])*500) <= b and row[1]>row[0]]
    if not 2 <= len(originals) <= 80:
        return None
    returns=source_callbacks(job,[(a,b)],round(duration*1000),window*1000)
    choices={}
    for item in returns:
        if any(item['start']<end and item['end']>start for start,end in songs):
            continue
        speech=[row[2] for row in lines if row[0] < item['end'] and row[1] > item['start']]
        choices[f'R{len(choices)+1}']=(item,' '.join(speech))
    if not choices:
        return None
    labels={f'S{i:02d}':i-1 for i in range(1,len(originals)+1)}
    material='\n'.join(f'{label} {originals[i][2]}' for label,i in labels.items())
    later='\n'.join(f'{label} {text}' for label,(_,text) in choices.items())
    identity=json.dumps([a,b,originals,choices],sort_keys=True,ensure_ascii=False)
    digest=hashlib.sha256(identity.encode()).hexdigest()[:20]
    path=job/f'callback-cut-{digest}-v2.json'
    cached=read_json(path)
    if isinstance(cached,dict):
        return cached or None
    schema={'type':'object','properties':{
        'first':{'type':'string','enum':list(labels)},'last':{'type':'string','enum':list(labels)},
        'callback':{'type':'string','enum':['none',*choices]}},
        'required':['first','last','callback'],'additionalProperties':False}
    prompt=f"""给新观众剪一条两段的对话。第一段保留连续原话，必须说明事情从何而来，把必要的梗讲清。第二段只能选同一话题后来有新回答、反转或回扣的一小段。仅仅重复同一个词不够，不能把另一个话题接上。无合适回扣则选 none。first 和 last 用 S 编号，不要把第一句剪成半句。callback 用 R 编号。
原选段：
{material}
稍后的原话：
{later}"""
    try:
        response=ask(prompt,schema)
    except (ModelResponseError,RuntimeError,OSError) as error:
        logging.warning('Optional callback draft unavailable: %s',error)
        return None
    if not isinstance(response,dict):
        return None
    item=choices.get(response.get('callback'))
    start=labels.get(response.get('first'))
    end=labels.get(response.get('last'))
    result={}
    if item and start is not None and end is not None and start<=end:
        candidate,_=item
        sequence=originals[start:end+1]
        phrase=candidate['phrase']
        if not any(phrase in phrases(row[2]) for row in sequence) or sequence[-1][1]-sequence[0][0]<3.5:
            sequence=context_for_phrase(originals,phrase)
        if not sequence:
            return None
        left=max(a,round(sequence[0][0]*1000))
        right=min(b,round(sequence[-1][1]*1000))
        ret_start,ret_end=round(candidate['start']*1000),round(candidate['end']*1000)
        continuity=all(next_row[0]-row[1] <= 5 for row,next_row in zip(sequence,sequence[1:]))
        grounded=any(phrase in phrases(row[2]) for row in sequence)
        if (grounded and continuity and right-left>=3500 and ret_start-right>=1200 and
                ret_end-ret_start>=1000 and right-left+ret_end-ret_start<=120000):
            result={'ranges':[[left,right],[ret_start,ret_end]],'phrase':phrase,
                    'opening':sequence[0][2],'callback':candidate['title']}
    write_json(path,result)
    return result or None

