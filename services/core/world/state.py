"""房间世界状态与动作的数据类（SQLite 持久化 + 广播载荷共用）。"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class WorldState:
    session_id: str
    lamp_on: bool = False
    lamp_changed_at: str | None = None
    lamp_reason: str | None = None
    lamp_changed_by: str | None = None
    updated_at: str | None = None


@dataclass(frozen=True, slots=True)
class WorldAction:
    """一次已经发生的世界动作（只递增，不表示用户命令）。"""

    action_id: str
    session_id: str
    kind: str
    value: bool
    reason: str
    source: str
    at: str


@dataclass(frozen=True, slots=True)
class PendingLamp:
    """对话里已经说出口、等本轮 chat.done 后生效的台灯动作。"""

    on: bool
    reason: str
