"""Build the local ASS overlay on the edited movie's zero-based timeline."""

HEADER = """[Script Info]
ScriptType: v4.00+
PlayResX: 1280
PlayResY: 720
WrapStyle: 0
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Default,Microsoft YaHei,39,&H00FFFFFF,&H00FFFFFF,&H00101015,&H70000000,-1,0,0,0,100,100,0,0,1,2.6,1,2,60,60,36,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""


def clock(centiseconds):
    seconds, fraction = divmod(centiseconds,100)
    minutes, seconds = divmod(seconds,60)
    hours, minutes = divmod(minutes,60)
    return f'{hours}:{minutes:02d}:{seconds:02d}.{fraction:02d}'


def plain(text):
    # User edits and ASR text must remain visible text, including possible ASS directives.
    return ' '.join(text.split()).translate(str.maketrans({'\\':'＼','{':'｛','}':'｝'}))


def render_overlay(rows, bilingual):
    events=[]
    for a,b,original,translation in rows:
        left,right=max(0,round(a*100)),round(b*100)
        zh,en=plain(translation),plain(original)
        if right <= left:
            continue
        caption = zh
        if bilingual and en and en != zh:
            caption = zh+r'\N{\fs30}'+en if zh else en
        if caption:
            events.append(f'Dialogue: 0,{clock(left)},{clock(right)},Default,,0,0,0,,{caption}')
    return HEADER+'\n'.join(events)+'\n' if events else ''

