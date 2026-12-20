"""相处摘要的自动触发（第三层记忆的后台整理）。

触发：
- 每 ``every_turns`` 轮用户对话完成后（等写回 settle 一小会儿）；
- 应用启动时检查已知会话（新会话/重启后的补整理）；
- 每轮后重置空闲计时器，连续 ``idle_seconds`` 秒无新对话时检查一次。

不变量：
- 真正调用整理前先比较当前记忆指纹与最新摘要的 evidence_hash；没有新证据/删除变化就不调模型；
- 与手动「整理记忆」共用同一把 asyncio 锁，避免并发写重复版本；
- 失败不覆盖旧版；自动失败按指数退避，手动失败也会让自动稍后再试；
- 自动整理失败只写日志，不影响聊天；``aclose`` 取消定时器/任务。
"""

from __future__ import annotations

import asyncio
import logging
import time
from typing import Any, Protocol

from memory.store import MemoryStore
from memory.summary import (
    MemorySummary,
    MemorySummaryStore,
    evidence_fingerprint,
    generate_memory_summary,
)

logger = logging.getLogger(__name__)

DEFAULT_EVERY_TURNS = 6
DEFAULT_IDLE_SECONDS = 180.0
DEFAULT_RETRY_BASE_SECONDS = 120.0
DEFAULT_MAX_RETRY_SECONDS = 1800.0
DEFAULT_TURN_SETTLE_SECONDS = 0.4


class ConsolidationRuntime(Protocol):
    """自动整理只需要的最小运行时面（ChatRuntime 满足）。"""

    settings: Any

    def create_provider(self) -> Any: ...


class MemoryConsolidationService:
    def __init__(
        self,
        *,
        runtime: ConsolidationRuntime,
        memories: MemoryStore,
        summaries: MemorySummaryStore,
        every_turns: int = DEFAULT_EVERY_TURNS,
        idle_seconds: float = DEFAULT_IDLE_SECONDS,
        retry_base_seconds: float = DEFAULT_RETRY_BASE_SECONDS,
        max_retry_seconds: float = DEFAULT_MAX_RETRY_SECONDS,
        turn_settle_seconds: float = DEFAULT_TURN_SETTLE_SECONDS,
    ) -> None:
        if every_turns < 1:
            raise ValueError("every_turns 必须 ≥ 1")
        if idle_seconds < 0 or retry_base_seconds < 0 or max_retry_seconds < 0:
            raise ValueError("时间参数不能为负数")
        if turn_settle_seconds < 0:
            raise ValueError("turn_settle_seconds 不能为负数")
        self._runtime = runtime
        self._memories = memories
        self._summaries = summaries
        self._every_turns = every_turns
        self._idle_seconds = idle_seconds
        self._retry_base_seconds = retry_base_seconds
        self._max_retry_seconds = max_retry_seconds
        self._turn_settle_seconds = turn_settle_seconds
        self._lock = asyncio.Lock()
        self._turns: dict[str, int] = {}
        self._idle_handles: dict[str, asyncio.TimerHandle] = {}
        self._tasks: set[asyncio.Task[None]] = set()
        self._failures: dict[str, int] = {}
        self._retry_after: dict[str, float] = {}
        self._last_error: dict[str, str] = {}
        self._last_success_at: dict[str, str] = {}
        self._last_trigger: dict[str, str] = {}
        self._started = False
        self._closed = False

    # ------------------------------------------------------------------
    # 指纹 / 检查
    # ------------------------------------------------------------------

    def needs_consolidation(self, session_id: str) -> bool:
        """当前记忆证据集合是否与最新摘要生成时不同（含来源被删）。"""
        records = self._memories.all(session_id, limit=1000)
        if not records:
            return False
        latest = self._summaries.latest(session_id)
        if latest is None:
            return True
        return latest.evidence_hash != evidence_fingerprint(records)

    def _known_sessions(self) -> list[str]:
        connection = self._memories.database.connect()
        try:
            rows = connection.execute(
                "SELECT session_id FROM memories UNION SELECT session_id FROM memory_summaries"
            ).fetchall()
        finally:
            connection.close()
        return [str(row[0]) for row in rows if str(row[0]).strip()]

    # ------------------------------------------------------------------
    # 调度入口
    # ------------------------------------------------------------------

    def start(self) -> None:
        """应用启动时调用一次：为已知会话做一次后台启动检查。"""
        if self._started or self._closed:
            return
        self._started = True
        for session_id in self._known_sessions():
            self._schedule(session_id, "auto_startup")

    def notify_turn(self, session_id: str) -> None:
        """一次正常用户对话回合成功完成后调用（非阻塞、同步）。"""
        if self._closed or not session_id:
            return
        count = self._turns.get(session_id, 0) + 1
        self._turns[session_id] = count
        self._reset_idle_timer(session_id)
        if count >= self._every_turns:
            self._turns[session_id] = 0
            self._schedule(session_id, "auto_turns", delay=self._turn_settle_seconds)

    def _reset_idle_timer(self, session_id: str) -> None:
        previous = self._idle_handles.pop(session_id, None)
        if previous is not None:
            previous.cancel()
        if self._idle_seconds <= 0 or self._closed:
            return
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return

        def fire() -> None:
            self._idle_handles.pop(session_id, None)
            self._schedule(session_id, "auto_idle")

        self._idle_handles[session_id] = loop.call_later(self._idle_seconds, fire)

    def _schedule(self, session_id: str, trigger: str, *, delay: float = 0.0) -> None:
        if self._closed:
            return
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return

        async def run() -> None:
            if delay > 0:
                await asyncio.sleep(delay)
            await self._run_auto(session_id, trigger)

        task: asyncio.Task[None] = loop.create_task(run(), name=f"memory-consolidation:{trigger}")
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def _run_auto(self, session_id: str, trigger: str) -> None:
        if self._closed:
            return
        now = time.monotonic()
        retry_at = self._retry_after.get(session_id, 0.0)
        if now < retry_at:
            logger.debug("自动整理处于退避中 session=%s retry_in=%.1fs", session_id, retry_at - now)
            return
        if self._lock.locked():
            logger.info("自动整理跳过：正在整理中 session=%s trigger=%s", session_id, trigger)
            return
        if not self.needs_consolidation(session_id):
            logger.info("自动整理跳过：无新证据 session=%s trigger=%s", session_id, trigger)
            return
        try:
            summary = await self.consolidate_now(session_id, trigger=trigger)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.warning(
                "自动整理失败 session=%s trigger=%s error=%s；保留旧摘要，稍后再试",
                session_id,
                trigger,
                exc,
            )
            return
        logger.info(
            "自动整理完成 session=%s trigger=%s version=%s", session_id, trigger, summary.version
        )

    # ------------------------------------------------------------------
    # 真正的整理（手动与自动共用）
    # ------------------------------------------------------------------

    async def consolidate_now(self, session_id: str, *, trigger: str = "manual") -> MemorySummary:
        """同步的一次整理（等锁）；手动按钮和自动任务都走这里。"""
        async with self._lock:
            return await self._consolidate_locked(session_id, trigger=trigger)

    async def _consolidate_locked(self, session_id: str, *, trigger: str) -> MemorySummary:
        started = time.monotonic()
        provider: Any = None
        try:
            config = self._runtime.settings.model_config()
            provider = self._runtime.create_provider()
            summary = await generate_memory_summary(
                session_id=session_id,
                memories=self._memories,
                summaries=self._summaries,
                provider=provider,
                model=config.model,
                trigger=trigger,
            )
        except Exception as exc:
            failures = self._failures.get(session_id, 0) + 1
            self._failures[session_id] = failures
            delay = self._retry_base_seconds * (2 ** min(failures - 1, 5))
            self._retry_after[session_id] = started + min(self._max_retry_seconds, delay)
            self._last_error[session_id] = str(exc) or type(exc).__name__
            raise
        else:
            self._failures.pop(session_id, None)
            self._retry_after.pop(session_id, None)
            self._last_error.pop(session_id, None)
            self._last_success_at[session_id] = summary.created_at
            self._last_trigger[session_id] = trigger
            return summary
        finally:
            if provider is not None:
                await provider.aclose()

    def status(self, session_id: str) -> dict[str, Any]:
        latest = self._summaries.latest(session_id)
        return {
            "enabled": True,
            "everyTurns": self._every_turns,
            "idleSeconds": self._idle_seconds,
            "turnsSinceCheck": self._turns.get(session_id, 0),
            "running": self._lock.locked(),
            "needsConsolidation": self.needs_consolidation(session_id),
            "lastError": self._last_error.get(session_id),
            "lastSuccessAt": self._last_success_at.get(session_id)
            or (latest.created_at if latest is not None else None),
            "lastTrigger": self._last_trigger.get(session_id)
            or (latest.trigger if latest is not None else None),
            "retrying": time.monotonic() < self._retry_after.get(session_id, 0.0),
        }

    async def aclose(self) -> None:
        """应用退出：取消计时器与在途任务（不写半成品摘要）。"""
        if self._closed:
            return
        self._closed = True
        for handle in self._idle_handles.values():
            handle.cancel()
        self._idle_handles.clear()
        tasks = [task for task in self._tasks if not task.done()]
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        self._tasks.clear()
