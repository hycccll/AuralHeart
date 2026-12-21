"""房间世界状态服务：快照、动作广播、对话里的待执行动作。"""

from __future__ import annotations

import logging
from datetime import UTC, datetime
from typing import TYPE_CHECKING
from uuid import uuid4

from protocol import (
    ActionStart,
    ActionStartPayload,
    WorldSnapshot,
    WorldSnapshotPayload,
)
from world.state import PendingLamp, WorldAction, WorldState
from world.store import WorldStore

if TYPE_CHECKING:
    from session.connection import ClientSession
    from session.hub import ConnectionHub

logger = logging.getLogger(__name__)


class WorldService:
    def __init__(self, store: WorldStore, hub: ConnectionHub | None = None) -> None:
        self.store = store
        self.hub = hub
        #: 对话工具登记的动作，等本轮 chat.done 之后才真正执行（每 session 最后一个决定生效）。
        self._pending: dict[str, PendingLamp] = {}

    def get_state(self, session_id: str) -> WorldState:
        return self.store.get(session_id)

    def known_sessions(self) -> list[str]:
        ids = set(self.store.list_session_ids())
        if self.hub is not None:
            ids.update(self.hub.characters())
        return sorted(ids)

    @staticmethod
    def snapshot_payload(state: WorldState) -> dict[str, object]:
        return {
            "lampOn": state.lamp_on,
            "lampChangedAt": state.lamp_changed_at,
            "lampReason": state.lamp_reason,
            "lampChangedBy": state.lamp_changed_by,
            "updatedAt": state.updated_at,
        }

    def _snapshot_message(self, state: WorldState) -> WorldSnapshot:
        return WorldSnapshot(
            type="world.snapshot",
            payload=WorldSnapshotPayload(**self.snapshot_payload(state)),
        )

    def context_line(self, session_id: str, now: datetime | None = None) -> str:
        """给聊天模型的房间现状提示（很短；只描述事实，不指挥用户）。"""
        state = self.store.get(session_id)
        local_now = now if now is not None else datetime.now().astimezone()
        lamp = "亮着" if state.lamp_on else "关着"
        return (
            f"（你自己房间的现状）现在是 {local_now.strftime('%H:%M')}，"
            f"书房书桌上的台灯{lamp}。这是你自己生活的房间。"
        )

    async def send_snapshot(self, session: ClientSession, trace_id: str) -> None:
        """session.open / 重连后先给一份只读快照（没有 world 行时是默认关灯）。"""
        session_id = session.character_id
        if not session_id:
            return
        await session.send(self._snapshot_message(self.store.get(session_id)), trace_id)

    async def apply_lamp(
        self,
        session_id: str,
        on: bool,
        *,
        reason: str,
        source: str,
        now: datetime | None = None,
    ) -> WorldAction | None:
        """执行一个台灯状态变更（tick 或对话 flush 调用）；幂等。"""
        at = (now or datetime.now(UTC)).astimezone(UTC).isoformat(timespec="seconds")
        state, changed = self.store.set_lamp(session_id, on, reason=reason, source=source, at=at)
        if not changed:
            return None
        action = WorldAction(
            action_id=f"act-{uuid4().hex[:16]}",
            session_id=session_id,
            kind="lamp",
            value=on,
            reason=reason,
            source=source,
            at=at,
        )
        await self._publish_action(session_id, action, state)
        return action

    async def _publish_action(
        self, session_id: str, action: WorldAction, state: WorldState
    ) -> None:
        if self.hub is None:
            return
        session = self.hub.get(session_id)
        if session is None or not session.opened:
            return
        from session.protocol_io import new_trace_id

        trace_id = new_trace_id()
        try:
            await session.send(
                ActionStart(
                    type="action.start",
                    payload=ActionStartPayload.model_validate(
                        {
                            "actionId": action.action_id,
                            "kind": action.kind,
                            "value": action.value,
                            "reason": action.reason,
                            "source": action.source,
                            "at": action.at,
                        }
                    ),
                ),
                trace_id,
            )
            await session.send(self._snapshot_message(state), trace_id)
        except Exception:
            logger.exception("广播房间动作失败（状态已持久化，session=%s）", session_id)

    # ------------------------------------------------------------------
    # 对话工具登记：先在回合说完，再在 chat.done 之后执行
    # ------------------------------------------------------------------
    def request_lamp(self, session_id: str, on: bool, reason: str = "") -> dict[str, object]:
        state = self.store.get(session_id)
        if state.lamp_on == on:
            return {
                "ok": True,
                "changed": False,
                "lampOn": on,
                "note": "台灯已经是这个状态了，不需要再动。",
            }
        self._pending[session_id] = PendingLamp(on=on, reason=reason.strip())
        return {
            "ok": True,
            "queued": True,
            "lampOnBefore": state.lamp_on,
            "note": "已记下：会在你这轮回复发送完毕后生效。",
        }

    async def flush_pending(self, session_id: str) -> WorldAction | None:
        pending = self._pending.pop(session_id, None)
        if pending is None:
            return None
        reason = pending.reason or ("她自己把台灯打开了" if pending.on else "她自己把台灯关了")
        return await self.apply_lamp(session_id, pending.on, reason=reason, source="dialogue")

    def discard_pending(self, session_id: str) -> None:
        self._pending.pop(session_id, None)
