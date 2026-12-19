"""写回候选抽取（规则版）：把一轮用户输入拆成值得长期记住的小句。

只收「约定 / 事实 / 偏好 / 情绪」四类（与检索门槛一致）；寒暄、指令、其他
不写进记忆库（原文仍在 messages 表）。同一轮内相同小句只留一次；无 LLM。
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from intent.classifier import classify_intent

INTENT_TO_MEMORY_TYPE: dict[str, str] = {
    "约定": "event",
    "事实": "fact",
    "偏好": "fact",
    "情绪": "emotion",
}
INTENT_TO_IMPORTANCE: dict[str, float] = {
    "约定": 0.7,
    "事实": 0.65,
    "偏好": 0.7,
    "情绪": 0.55,
}
#: 低于此重要度的候选不写回（与抽取阈值一起作为初始化过滤）。
MIN_WRITEBACK_IMPORTANCE = 0.5
MAX_CANDIDATES_PER_TURN = 5

_SENTENCE = re.compile(r"[^。！？!?；;\n]+[。！？!?；;]?")


@dataclass(frozen=True, slots=True)
class MemoryCandidate:
    content: str
    type: str
    importance: float


def extract_memory_candidates(
    user_text: str, *, max_candidates: int = MAX_CANDIDATES_PER_TURN
) -> list[MemoryCandidate]:
    """按句拆分 → 意图判断 → 过滤/去重/限条数；不做 I/O。"""
    candidates: list[MemoryCandidate] = []
    seen: set[str] = set()
    for raw in _SENTENCE.findall(user_text):
        piece = raw.strip()
        if not piece:
            continue
        # 问句不是稳定事实（如「我喜欢喝什么？」），不写回。
        if piece.endswith(("？", "?")):
            continue
        content = piece.rstrip("。！!；;，, ").strip()
        if not content:
            continue
        result = classify_intent(content)
        memory_type = INTENT_TO_MEMORY_TYPE.get(result.intent)
        if memory_type is None:
            continue
        importance = INTENT_TO_IMPORTANCE[result.intent]
        if importance < MIN_WRITEBACK_IMPORTANCE:
            continue
        key = "".join(content.split()).casefold()
        if key in seen:
            continue
        seen.add(key)
        candidates.append(MemoryCandidate(content=content, type=memory_type, importance=importance))
        if len(candidates) >= max_candidates:
            break
    return candidates
