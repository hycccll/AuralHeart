"""记忆动力学：读取时派生 D / S / E / F，不回写原文。

- 按类型半衰期；重要度豁免只作用于衰减：λ_eff = λ0·(1−0.95·importance)；
- D 还受巩固 C（减缓）与干扰 I（加速）调制；
- F 用 D 的衰减率 floor，最少为 1；
- 所有持久原文/元数据不改写，派生结果只在读取时计算。
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import UTC, datetime

from memory.store import MemoryRecord

#: (D 细节, S 意义, E 情绪) 半衰期（天）；中间值供后续配置化。
HALF_LIVES_DAYS: dict[str, tuple[float, float, float]] = {
    "fact": (180.0, 365.0, 30.0),
    "event": (60.0, 180.0, 14.0),
    "emotion": (14.0, 60.0, 90.0),
    "smalltalk": (7.0, 14.0, 7.0),
}
IMPORTANCE_EXEMPTION = 0.95
CONSOLIDATION_SLOWING = 0.5
INTERFERENCE_SPEEDING = 0.5


@dataclass(frozen=True, slots=True)
class DerivedState:
    """当前可回忆程度（读取派生，不落库、不回写原记录）。"""

    d: float
    s: float
    e: float
    f: int


def parse_time(value: str) -> datetime:
    """解析存储的 ISO 时间；无时区按 UTC。"""
    parsed = datetime.fromisoformat(value)
    return parsed if parsed.tzinfo is not None else parsed.replace(tzinfo=UTC)


def age_days(created_at: str, now: datetime) -> float:
    return max(0.0, (now - parse_time(created_at)).total_seconds() / 86_400)


def _decay(initial: float, half_life: float, days: float, importance: float) -> float:
    """λ_eff 含重要度豁免；返回 0–1 的当前强度。"""
    if initial <= 0:
        return 0.0
    rate = math.log(2) / half_life
    effective = rate * (1.0 - IMPORTANCE_EXEMPTION * importance)
    return max(0.0, min(1.0, initial * math.exp(-effective * days)))


def derive_state(record: MemoryRecord, now: datetime | None = None) -> DerivedState:
    """按记录的类型半衰期与重要度计算当前 D/S/E/F（不修改 record）。"""
    current = now or datetime.now(UTC)
    days = age_days(record.created_at, current)
    half_d, half_s, half_e = HALF_LIVES_DAYS.get(record.type, HALF_LIVES_DAYS["smalltalk"])
    # D 额外受 C 减缓、I 加速；S/E 只吃重要度豁免。
    modifier = (1.0 - CONSOLIDATION_SLOWING * record.c) * (1.0 + INTERFERENCE_SPEEDING * record.i)
    rate_d = (math.log(2) / half_d) * (1.0 - IMPORTANCE_EXEMPTION * record.importance)
    d = max(0.0, min(1.0, record.d0 * math.exp(-rate_d * modifier * days)))
    s = _decay(record.s, half_s, days, record.importance)
    e = _decay(record.e0, half_e, days, record.importance)
    f = max(1, math.floor(record.f0 * math.exp(-rate_d * modifier * days)))
    return DerivedState(d=d, s=s, e=e, f=f)
