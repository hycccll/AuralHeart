"""自驱世界 tick：按时间/状态让澄音自己开关台灯（很轻，不调模型）。"""

from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import Callable, Sequence
from datetime import datetime

from world.policy import desired_lamp
from world.service import WorldService
from world.state import WorldAction

logger = logging.getLogger(__name__)

DEFAULT_WORLD_TICK_INTERVAL_S = 45.0
DEFAULT_MANUAL_GRACE_S = 4 * 3600.0


class WorldTickService:
    """轻量生活节拍：只做本地状态机；不产生聊天消息、不消耗模型额度。"""

    def __init__(
        self,
        world: WorldService,
        *,
        interval_s: float = DEFAULT_WORLD_TICK_INTERVAL_S,
        manual_grace_s: float = DEFAULT_MANUAL_GRACE_S,
        now_fn: Callable[[], datetime] | None = None,
    ) -> None:
        if interval_s <= 0:
            raise ValueError("interval_s 必须大于 0")
        if manual_grace_s < 0:
            raise ValueError("manual_grace_s 不能为负数")
        self.world = world
        self.interval_s = interval_s
        self.manual_grace_s = manual_grace_s
        self._now_fn = now_fn or (lambda: datetime.now().astimezone())
        self._task: asyncio.Task[None] | None = None

    def start(self) -> None:
        if self._task is None or self._task.done():
            self._task = asyncio.create_task(self._run(), name="world-tick")

    async def aclose(self) -> None:
        task = self._task
        self._task = None
        if task is None:
            return
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task

    async def _run(self) -> None:
        while True:
            try:
                await self.tick_once()
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("world tick 失败（下一拍继续）")
            await asyncio.sleep(self.interval_s)

    async def tick_once(
        self,
        *,
        now: datetime | None = None,
        session_ids: Sequence[str] | None = None,
    ) -> list[WorldAction]:
        """推进一拍；可注入 now/session_ids 便于单测。返回实际发生的动作。"""
        current = now if now is not None else self._now_fn()
        if current.tzinfo is None:
            current = current.astimezone()
        intent = desired_lamp(current)
        if intent is None:
            return []
        targets = list(session_ids) if session_ids is not None else self.world.known_sessions()
        actions: list[WorldAction] = []
        for session_id in targets:
            state = self.world.get_state(session_id)
            if state.lamp_on == intent.on:
                continue
            if state.lamp_changed_by == "dialogue" and state.lamp_changed_at:
                try:
                    changed_at = datetime.fromisoformat(state.lamp_changed_at)
                except ValueError:
                    changed_at = None
                if (
                    changed_at is not None
                    and (current - changed_at).total_seconds() < self.manual_grace_s
                ):
                    # 她刚自己决定过灯的状态（哪怕和作息相反），让 tick 尊重一会儿。
                    continue
            action = await self.world.apply_lamp(
                session_id,
                intent.on,
                reason=intent.reason,
                source="tick",
                now=current,
            )
            if action is not None:
                actions.append(action)
        return actions
