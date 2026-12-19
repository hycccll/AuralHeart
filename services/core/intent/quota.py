"""检索配额：默认 total 20 = 基础 15 + 意图 tag 专查 5；配置驱动。

只有需要回忆的意图（约定 / 事实 / 偏好 / 情绪）才给配额；日常/指令/其他为 0
（不查库，即「非每轮」的第一层门槛）。配额只是候选上限，仍需经 R 分/压制过滤。
"""

from __future__ import annotations

from dataclasses import dataclass

RETRIEVAL_INTENTS: frozenset[str] = frozenset({"约定", "事实", "偏好", "情绪"})


@dataclass(frozen=True, slots=True)
class QuotaConfig:
    total: int = 20
    base: int = 15
    #: 意图 tag → 专查配额；未列出的意图不检索
    intent_tags: tuple[tuple[str, int], ...] = (
        ("约定", 5),
        ("事实", 5),
        ("偏好", 5),
        ("情绪", 5),
    )

    def tag_quota(self, intent: str) -> int:
        return dict(self.intent_tags).get(intent, 0)

    def quota_for(self, intent: str) -> int:
        """本轮最多取回的候选数；0 = 不检索。"""
        extra = self.tag_quota(intent)
        if extra <= 0:
            return 0
        return max(0, min(self.total, self.base + extra))


DEFAULT_QUOTA = QuotaConfig()
