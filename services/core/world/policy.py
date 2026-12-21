"""自驱生活的最小时段规则：她自己的台灯什么时候该开/关。"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

EVENING_START_MINUTES = 18 * 60 + 30
SLEEP_START_MINUTES = 23 * 60 + 30
MORNING_END_MINUTES = 6 * 60 + 30


@dataclass(frozen=True, slots=True)
class LampIntent:
    on: bool
    reason: str


def desired_lamp(local_now: datetime) -> LampIntent | None:
    """18:30–23:30 想亮灯；23:30–06:30 想关灯；白天返回 None（不主动改）。"""
    minute = local_now.hour * 60 + local_now.minute
    if EVENING_START_MINUTES <= minute < SLEEP_START_MINUTES:
        return LampIntent(on=True, reason="天黑了，书桌这边有点暗，把台灯打开吧")
    if minute >= SLEEP_START_MINUTES or minute < MORNING_END_MINUTES:
        return LampIntent(on=False, reason="夜深了，把台灯关掉，准备休息")
    return None
