"""主动发起（阶段 0.5 后半，最小 MVP）：沉默一段时间后的“主动关心”。

- 触发源本版只有「沉默关心 / idle care」：用户一段时间没说话、最近一条是正常回复、
  主动开关打开、未超过每日上限/最小间隔/安静时段、且上一条不是未回应的主动消息。
- 只对当前在线（已 session.open）且不忙的连接生成；离线不追补。
- 生成走同一个 ``stream_turn(proactive=True)``：先发 ``chat.accepted(kind=proactive)``，
  再流式多气泡；消息带 ``proactive=1`` 落库；不写用户消息、不触发用户文本的记忆写回。
- 约定到点 / life tick / 关系情绪调制是后续，不在这里伪装实现。
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, time, timedelta
from typing import TYPE_CHECKING

from emotion.person import PersonState, emotion_family
from protocol import ChatAccepted, ChatAcceptedPayload
from session.chat_worker import ensure_chat_worker
from session.protocol_io import new_trace_id

if TYPE_CHECKING:
    from session.chat import ChatRuntime
    from session.connection import ClientSession
    from session.hub import ConnectionHub

logger = logging.getLogger(__name__)


#: 主动消息占住 chat_worker 槽位时向 session 请求的类型（见 connection.busy）。
@dataclass(frozen=True, slots=True)
class ProactiveSettings:
    enabled: bool
    idle_minutes: int
    daily_limit: int
    min_gap_minutes: int
    quiet_start: str
    quiet_end: str


def _parse_iso(value: str) -> datetime | None:
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    return parsed if parsed.tzinfo is not None else parsed.replace(tzinfo=UTC)


def _parse_clock(value: str, fallback: time) -> time:
    try:
        hour_text, minute_text = value.split(":")
        return time(int(hour_text), int(minute_text))
    except (ValueError, TypeError):
        return fallback


def in_quiet_hours(local_time: time, start: str, end: str) -> bool:
    """安静时段 [start, end)；start > end 表示跨午夜（如 23:00–08:00）。"""
    start_at = _parse_clock(start, time(23, 0))
    end_at = _parse_clock(end, time(8, 0))
    if start_at == end_at:
        return False
    if start_at < end_at:
        return start_at <= local_time < end_at
    return local_time >= start_at or local_time < end_at


def relationship_gate(
    person: PersonState, last_emotion: str | None = None
) -> tuple[float, str | None]:
    """关系/情绪调制：返回 idle 门槛乘数；第二个值非 None 表示不发（软闸）。"""
    if person.trust < 0.2:
        return 1.0, "low_trust"
    if person.boundary_comfort < 0.3:
        return 1.0, "low_boundary_comfort"
    multiplier = 1.0
    if person.trust < 0.4:
        multiplier = max(multiplier, 1.5)
    if person.attachment < 0.25:
        multiplier = max(multiplier, 1.25)
    if person.boundary_comfort < 0.45:
        multiplier = max(multiplier, 1.5)
    if person.loss > 0.35:
        multiplier = max(multiplier, 1.25)
    family = emotion_family(last_emotion or "")
    if family in ("sad", "fear", "anger"):
        multiplier = max(multiplier, 1.25)
    elif (
        family in ("positive", "trust", "calm")
        and person.trust >= 0.7
        and person.attachment >= 0.6
        and person.boundary_comfort >= 0.45
    ):
        multiplier = min(multiplier, 0.85)
    return multiplier, None


def evaluate_idle_proactive(
    *,
    now: datetime,
    settings: ProactiveSettings,
    last_user_at: datetime | None,
    last_proactive_at: datetime | None,
    sent_today: int,
    latest_role: str | None,
    latest_proactive: bool,
    person: PersonState | None = None,
    last_emotion: str | None = None,
) -> tuple[bool, str]:
    """纯策略判断；返回 (可否发送, 原因)。硬上限先于任何别的东西。"""
    if not settings.enabled:
        return False, "disabled"
    if last_user_at is None:
        return False, "no_history"
    if latest_role != "assistant":
        return False, "last_not_assistant"
    if latest_proactive:
        return False, "unanswered_proactive"
    if sent_today >= settings.daily_limit:
        return False, "daily_limit"
    if last_proactive_at is not None and now - last_proactive_at < timedelta(
        minutes=settings.min_gap_minutes
    ):
        return False, "min_gap"
    if in_quiet_hours(
        now.astimezone().time().replace(tzinfo=None), settings.quiet_start, settings.quiet_end
    ):
        return False, "quiet_hours"
    effective_idle = float(settings.idle_minutes)
    if person is not None:
        multiplier, blocked = relationship_gate(person, last_emotion)
        if blocked is not None:
            return False, blocked
        effective_idle = settings.idle_minutes * multiplier
    if now - last_user_at < timedelta(minutes=effective_idle):
        return False, ("relationship_not_idle" if person is not None else "not_idle")
    return True, "due"


class ProactiveService:
    """由 FastAPI lifespan 启动的后台扫描器；测试可直接 async 调 scan(now=...)。"""

    def __init__(
        self,
        runtime: ChatRuntime,
        hub: ConnectionHub,
        *,
        interval_seconds: float = 30.0,
        now_fn: Callable[[], datetime] | None = None,
    ) -> None:
        self.runtime = runtime
        self.hub = hub
        self.interval_seconds = interval_seconds
        self._now = now_fn or (lambda: datetime.now(UTC))
        self._task: asyncio.Task[None] | None = None
        self._last_attempt_at: dict[str, datetime] = {}

    async def start(self) -> None:
        if self._task is not None and not self._task.done():
            return
        self._task = asyncio.create_task(self._run())

    async def stop(self) -> None:
        task = self._task
        self._task = None
        if task is not None:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task

    async def _run(self) -> None:
        while True:
            await asyncio.sleep(self.interval_seconds)
            try:
                await self.scan()
            except Exception:
                logger.exception("主动消息扫描异常（不会影响聊天）")

    async def scan(self, now: datetime | None = None) -> list[str]:
        """扫一遍在线会话；返回本次真正开始生成主动消息的 characterId 列表。"""
        current = now if now is not None else self._now()
        conversations = self.runtime.conversations
        if conversations is None:
            return []
        snap = self.runtime.settings.snapshot()
        settings = ProactiveSettings(
            enabled=snap.proactive_enabled,
            idle_minutes=snap.proactive_idle_minutes,
            daily_limit=snap.proactive_daily_limit,
            min_gap_minutes=snap.proactive_min_gap_minutes,
            quiet_start=snap.proactive_quiet_start,
            quiet_end=snap.proactive_quiet_end,
        )
        if not settings.enabled:
            return []

        sent: list[str] = []
        for character_id in list(self.hub.characters()):
            session = self.hub.get(character_id)
            if session is None or not session.opened or session.busy:
                continue
            last_attempt = self._last_attempt_at.get(character_id)
            if last_attempt is not None and current - last_attempt < timedelta(
                minutes=max(settings.min_gap_minutes, 1)
            ):
                continue

            latest = conversations.latest_message(character_id)
            if latest is None:
                continue
            last_user = conversations.last_user_message(character_id)
            last_proactive = conversations.last_proactive_message(character_id)
            local_now = current.astimezone()
            midnight = local_now.replace(hour=0, minute=0, second=0, microsecond=0)
            sent_today = conversations.count_proactive_since(
                character_id, midnight.astimezone(UTC).isoformat()
            )
            person_store = self.runtime.person_store
            person = person_store.get(character_id) if person_store is not None else None
            last_emotion: str | None = None
            if person_store is not None:
                history = person_store.history(character_id, limit=1)
                if history:
                    last_emotion = str(history[0].get("cause") or "") or None
            allowed, reason = evaluate_idle_proactive(
                now=current,
                settings=settings,
                last_user_at=_parse_iso(last_user.created_at) if last_user else None,
                last_proactive_at=(
                    _parse_iso(last_proactive.created_at) if last_proactive else None
                ),
                sent_today=sent_today,
                latest_role=latest.role,
                latest_proactive=latest.proactive,
                person=person,
                last_emotion=last_emotion,
            )
            if not allowed:
                logger.debug("主动消息未发送 character=%s reason=%s", character_id, reason)
                continue

            self._last_attempt_at[character_id] = current
            await self._send(session)
            sent.append(character_id)
        return sent

    async def _send(self, session: ClientSession) -> None:
        from session.chat import stream_turn

        trace_id = new_trace_id()
        turn = session.new_turn(trace_id)
        await session.send(
            ChatAccepted(
                type="chat.accepted",
                payload=ChatAcceptedPayload(
                    turnId=turn.turn_id, userMessageIds=[], kind="proactive"
                ),
            ),
            trace_id,
        )
        turn.task = session.start_task(
            stream_turn(session, turn, [], self.runtime, proactive=True),
            trace_id=trace_id,
        )
        # 占住 chat_worker 槽位，避免主动消息生成期间用户消息并发发起另一轮模型请求。
        session.chat_worker = turn.task
        try:
            await turn.task
        except asyncio.CancelledError:
            current = asyncio.current_task()
            if current is not None and current.cancelling():
                raise
        finally:
            session.discard_turn(turn.turn_id)
            if session.chat_queue:
                ensure_chat_worker(session, self.runtime, trace_id)
