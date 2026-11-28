import re
from datetime import date


VIEWER_GUIDE = '''目标观众是没追过这场直播的中文 B 站观众。优先选开头几句能听懂、很快出现具体动作或问题、结尾有反差或反应的片段。
游戏优先怪操作的后果、离谱失误、队友互坑和主播接招；日常走图、汇报进度和泛聊游戏名称优先级低。
闲聊优先意外答案、文化差异、互相拆台和能讲完的故事。能在 20 至 120 秒内完整看懂优先，单个短梗可更短。
标题写出人、动作或矛盾。看点写具体的笑点或反差，不要用“引发热议”“爆笑全场”等无证据套话。
5 分是路人也能立刻看懂的明显反差或笑点，4 分是值得听完的意外回答、明白的笑点或故事转折，3 分是有主题但没有明确看点，1 至 2 分是日常铺垫。
只列 4 至 5 分的片段，数量可以为零。'''

# Public topics reviewed on 2026-11-25. Relevance is based on the replay's own transcript.
CURRENT_TOPICS = (
    (date(2026, 12, 14), re.compile(r'\bhalo\b|光环', re.IGNORECASE),
     '《光环》近期适合关注老战役的新玩家反应、系列记忆和规则反差。单提作品名或关卡进度无需加分。'),
    (date(2026, 12, 3), re.compile(r'azur promilia|蓝色星原|蓝色星原旅谣', re.IGNORECASE),
     '《蓝色星原：旅谣》公测窗口，优先有明确玩法反应或印象反差的一段。'),
    (date(2026, 12, 8), re.compile(r'zenless zone zero|绝区零|挽昼', re.IGNORECASE),
     '《绝区零》新角色和版本讨论窗口，优先能独立理解的具体反应或观点。'),
)


def viewer_guidance(transcript):
    today = date.today()
    related = [note for expires, names, note in CURRENT_TOPICS if today <= expires and names.search(transcript)]
    if related:
        return (f'{VIEWER_GUIDE}\n这次素材里碰到的近期公开话题，在看点相近时可优先考虑。'
                '只有片段确实提到相关内容才能写入标题或摘要。\n' + '\n'.join(related))
    return VIEWER_GUIDE
