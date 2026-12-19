"""意图识别（规则优先）：7 类 + confidence；低置信落「日常」。

后续可加 LLM 兜底；当前规则已能决定「这一轮是否需要查记忆」。
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from intent.quota import RETRIEVAL_INTENTS

INTENTS: tuple[str, ...] = ("约定", "事实", "偏好", "情绪", "日常", "指令", "其他")

_TIME_RE = re.compile(
    r"(今天|明天|后天|今晚|明晚|下周|周末|\d+\s*点|\d+\s*月|\d+\s*[日号]|星期[一二三四五六日天])"
)
_AGREE_WORDS = ("提醒我", "叫我", "约定", "约好", "答应", "不见不散", "定个", "到时候", "记得提醒")
_PREF_WORDS = (
    "我喜欢",
    "我最喜欢",
    "我不喜欢",
    "我讨厌",
    "我爱吃",
    "我不爱吃",
    "我受不了",
    "我习惯",
    "我偏好",
    "我更喜欢",
    "我希望",
    "别叫我",
    "别给我",
    "最爱",
)
_FACT_WORDS = (
    "我叫",
    "我是",
    "我住",
    "我家",
    "我生日",
    "我今年",
    "我养",
    "我在",
    "我的",
    "我男朋友",
    "我女朋友",
    "我对象",
    "我朋友",
    "我妈妈",
    "我爸爸",
    "我姐",
    "我哥",
    "我毕业",
    "我工作",
    "我属",
    "还记得",
    "记得吗",
    "之前说过",
    "以前说过",
)
_EMOTION_WORDS = (
    "难过",
    "伤心",
    "好累",
    "很累",
    "累了",
    "好烦",
    "烦死",
    "焦虑",
    "紧张",
    "委屈",
    "孤独",
    "想哭",
    "崩溃",
    "开心",
    "高兴",
    "压力",
    "生气",
    "难受",
    "郁闷",
    "心累",
    "好丧",
    "emo",
    "失落",
    "害怕",
)
_COMMAND_WORDS = (
    "帮我",
    "给我",
    "查一下",
    "查查",
    "搜索",
    "提醒我",
    "记住",
    "写一份",
    "翻译",
    "打开",
    "关掉",
    "生成",
    "总结一下",
    "改一下",
    "把这段",
)
_GREETING_WORDS = (
    "你好",
    "在吗",
    "早安",
    "早上好",
    "午安",
    "晚上好",
    "晚安",
    "谢谢",
    "哈哈",
    "嗨",
    "hi",
    "hello",
)


@dataclass(frozen=True, slots=True)
class IntentResult:
    intent: str
    confidence: float
    slots: dict[str, str] = field(default_factory=dict)

    @property
    def needs_retrieval(self) -> bool:
        return self.intent in RETRIEVAL_INTENTS and self.confidence >= 0.55


def _hits(text: str, words: tuple[str, ...]) -> int:
    return sum(1 for word in words if word in text)


def classify_intent(text: str) -> IntentResult:
    """规则分类。合并了多种线索时取分数最高者；无规则命中→其他（低置信）。"""
    raw = text.strip()
    if not raw:
        return IntentResult("日常", 0.3)
    lower = raw.lower()
    scores: dict[str, int] = {
        "约定": _hits(lower, _AGREE_WORDS)
        + (
            1
            if _TIME_RE.search(raw)
            and any(k in raw for k in ("一起", "见面", "见", "叫我", "提醒"))
            else 0
        ),
        "偏好": _hits(lower, _PREF_WORDS),
        "事实": _hits(lower, _FACT_WORDS),
        "情绪": _hits(lower, _EMOTION_WORDS),
        "指令": _hits(lower, _COMMAND_WORDS),
        "日常": _hits(lower, _GREETING_WORDS),
    }
    # 优先序：情绪/偏好/事实/约定/指令/日常（同等分数时保留更具体的意图）
    order = ("情绪", "偏好", "事实", "约定", "指令", "日常")
    best = max(order, key=lambda name: scores[name])
    if scores[best] == 0:
        return IntentResult("其他", 0.3)
    confidence = min(0.95, 0.55 + 0.1 * scores[best])
    slots: dict[str, str] = {}
    time_match = _TIME_RE.search(raw)
    if time_match:
        slots["time"] = time_match.group(1)
    return IntentResult(best, confidence, slots)
