"""刚回忆即压制：s(t)=s0·e^(−t/T_type)，s>0.6 不再注入。

- 按类型 T_type：fact 7 天 / event 3 天 / emotion 2 天 / smalltalk 1 天；
- **与 importance 无关**（重要度豁免只作用于衰减半衰期，不作用于压制）；
- 未召回过的记忆 s=0；召回后由 MemoryRetriever.mark_injected 写 last_recalled_at。
"""

from __future__ import annotations

import math
from datetime import UTC, datetime

from memory.decay import parse_time
from memory.store import MemoryRecord

SUPPRESSION_DAYS: dict[str, float] = {
    "fact": 7.0,
    "event": 3.0,
    "emotion": 2.0,
    "smalltalk": 1.0,
}
SUPPRESSION_CUTOFF = 0.6


def suppression_strength(record: MemoryRecord, now: datetime | None = None) -> float:
    """当前压制强度 s（0–1）；从未召回为 0。"""
    if record.last_recalled_at is None:
        return 0.0
    current = now or datetime.now(UTC)
    try:
        since = max(0.0, (current - parse_time(record.last_recalled_at)).total_seconds() / 86_400)
    except ValueError:
        return 0.0
    period = SUPPRESSION_DAYS.get(record.type, 1.0)
    return min(1.0, math.exp(-since / period))


def is_suppressed(record: MemoryRecord, now: datetime | None = None) -> bool:
    """s > 0.6 时不得注入。"""
    return suppression_strength(record, now) > SUPPRESSION_CUTOFF


def suppression_multiplier(record: MemoryRecord, now: datetime | None = None) -> float:
    """有效分系数 (1−s)；仅对未达压制阈值（s ≤ 0.6）的记录有意义。"""
    return 1.0 - suppression_strength(record, now)
