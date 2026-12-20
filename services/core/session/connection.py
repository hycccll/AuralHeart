"""WS 连接状态与生命周期（T-S2 拆分后）：连接期上下文、turn/task、发送与清理。

策略（T1-2 约定，行为未变）：

**握手**
- 连接建立后第一条业务消息必须是 ``session.open``；未握手就发 ``chat.send`` /
  ``chat.cancel`` 一律回 ``protocol_error``。
- §8 没有 ``session.opened`` 成功 ack（docs/协议消息说明.md §6-4），所以成功
  不回消息，客户端以“未收到 error”为成功；失败回 ``error``。
- 同一连接重复 open：characterId 相同则幂等（可更新 contextWindowTokens），
  不同则 ``protocol_error``（P0 单连接单角色）。

**清理**
- 客户端断开/静默超时/连接异常都走同一个 ``shutdown``：取消心跳任务、取消所有
  进行中的 turn、清空会话与任务集合；重连是全新连接，需重新握手。

入站帧循环在 ``session.dispatch``、心跳在 ``session.heartbeat``；本模块只保留
连接状态、发送、关闭与任务管理。
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import time
import uuid
from collections.abc import Coroutine
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from fastapi import WebSocket

from protocol import ErrorCode, ErrorMessage, ErrorPayload, ServerToClientMessage
from session import heartbeat
from session.dispatch import INTERNAL_ERROR_TEXT, serve
from session.protocol_io import encode_server_message, encode_transport_frame, new_turn_id
from session.registry import HandlerRegistry

if TYPE_CHECKING:
    from session.chat import ChatRuntime
    from session.hub import ConnectionHub

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class ServerConfig:
    """WS 连接策略。时间单位秒；测试可覆盖为小值。

    ``heartbeat_timeout_s`` 必须大于 ``heartbeat_interval_s``，否则连接会在
    首次心跳发出前就被判静默。
    """

    heartbeat_interval_s: float = 20.0
    heartbeat_timeout_s: float = 60.0
    #: chat.send 桩流每片之间的间隔；测试可设 0，取消用例可加大。
    chunk_delay_s: float = 0.05
    #: 多条气泡之间的人工停顿（秒）：前一条显示完，等这么久再开下一条；首个气泡不等。
    bubble_delay_s: float = 0.6
    #: 单帧上限（字符/字节数），防止一次性读入超大 payload。
    max_message_chars: int = 1_000_000
    #: 静默超时的 WS close code（1001 = going away，客户端可重连）。
    silence_close_code: int = 1001

    def __post_init__(self) -> None:
        if self.heartbeat_interval_s <= 0:
            raise ValueError("heartbeat_interval_s 必须大于 0")
        if self.heartbeat_timeout_s <= self.heartbeat_interval_s:
            raise ValueError("heartbeat_timeout_s 必须大于 heartbeat_interval_s")
        if self.chunk_delay_s < 0:
            raise ValueError("chunk_delay_s 不能为负数")
        if self.bubble_delay_s < 0:
            raise ValueError("bubble_delay_s 不能为负数")
        if self.max_message_chars <= 0:
            raise ValueError("max_message_chars 必须大于 0")


@dataclass(slots=True)
class Turn:
    """一个聊天回合的运行时状态；turnId 由服务端生成并从首个 delta 下发。"""

    turn_id: str
    trace_id: str
    task: asyncio.Task[None] | None = None


class ClientSession:
    """单条 WS 连接的会话状态；主循环委托给 ``session.dispatch.serve``。"""

    def __init__(
        self,
        websocket: WebSocket,
        registry: HandlerRegistry,
        config: ServerConfig,
        chat_runtime: ChatRuntime | None = None,
        hub: ConnectionHub | None = None,
    ) -> None:
        self.websocket = websocket
        self.registry = registry
        self.config = config
        #: T2-6 聊天运行时（读设置 → ModelProvider）；None 时 chat.send 回可读错误。
        self.chat_runtime = chat_runtime
        self.hub = hub
        self.connection_id = f"ws-{uuid.uuid4().hex[:12]}"
        self.character_id: str | None = None
        self.context_window_tokens: int | None = None

        self._turns: dict[str, Turn] = {}
        #: chat_worker 的入站 inbox：`(text, trace_id)` 按到达顺序；由 chat_worker 取批。
        self.chat_queue: list[tuple[str, str]] = []
        self.chat_worker: asyncio.Task[None] | None = None
        self._tasks: set[asyncio.Task[None]] = set()
        self._send_lock = asyncio.Lock()
        self.closed = False
        self._shutdown_done = False
        self.last_inbound = time.monotonic()
        self._heartbeat_task: asyncio.Task[None] | None = None

    @property
    def opened(self) -> bool:
        """是否已完成 ``session.open``。"""
        return self.character_id is not None

    def bind(self, character_id: str, context_window_tokens: int) -> None:
        """记录握手成功后的连接级会话信息。"""
        self.character_id = character_id
        self.context_window_tokens = context_window_tokens
        if self.hub is not None:
            self.hub.attach(self)

    @property
    def busy(self) -> bool:
        """正在进行对话生成/有排队消息/主动消息生成中；主动触发前用它避让。"""
        return bool(self._turns or self.chat_queue) or (
            self.chat_worker is not None and not self.chat_worker.done()
        )

    def new_turn(self, trace_id: str) -> Turn:
        """登记一个新回合（供 chat.cancel 按 turnId 查找）。"""
        turn = Turn(turn_id=new_turn_id(), trace_id=trace_id)
        self._turns[turn.turn_id] = turn
        return turn

    def pop_turn(self, turn_id: str) -> Turn | None:
        """取出并移除回合；不存在/已结束返回 None。"""
        return self._turns.pop(turn_id, None)

    def discard_turn(self, turn_id: str) -> None:
        """回合结束时清理（幂等）。"""
        self._turns.pop(turn_id, None)

    def start_task(
        self, coroutine: Coroutine[Any, Any, None], *, trace_id: str
    ) -> asyncio.Task[None]:
        """启动后台任务并强引用，避免 task 被 GC；异常统一脱敏回 error。"""
        task = asyncio.create_task(self._guarded(coroutine, trace_id))
        self._tasks.add(task)
        task.add_done_callback(lambda finished: self._tasks.discard(finished))
        return task

    async def send(self, message: ServerToClientMessage, trace_id: str) -> None:
        """串行发送一条 S→C 消息（信封顶层带 traceId）。"""
        if self.closed:
            return
        frame = encode_server_message(message, trace_id)
        async with self._send_lock:
            if self.closed:
                return
            await self.websocket.send_json(frame)

    async def send_transport(self, frame_type: str, trace_id: str) -> None:
        """发送 §8 之外的传输心跳帧。"""
        if self.closed:
            return
        frame = encode_transport_frame(frame_type, trace_id)
        async with self._send_lock:
            if self.closed:
                return
            await self.websocket.send_json(frame)

    async def close_quietly(self, code: int, reason: str) -> None:
        """标记关闭并尽力 close；关闭失败不向外抛。"""
        self.closed = True
        with contextlib.suppress(Exception):
            await self.websocket.close(code=code, reason=reason)

    async def run(self) -> None:
        """连接主循环入口：accept → 心跳任务 → 分发循环 → 统一清理。"""
        await self.websocket.accept()
        self.last_inbound = time.monotonic()
        self._heartbeat_task = asyncio.create_task(heartbeat.heartbeat_loop(self))
        logger.info("WS 连接建立 connectionId=%s", self.connection_id)
        try:
            await serve(self)
        finally:
            await self.shutdown()

    async def shutdown(self) -> None:
        """统一清理：心跳、进行中的 turn、任务集合与连接对象。"""
        if self._shutdown_done:
            return
        self._shutdown_done = True
        self.closed = True
        if self.hub is not None:
            self.hub.detach(self)

        worker = self.chat_worker
        self.chat_worker = None
        if worker is not None and not worker.done():
            worker.cancel()

        heartbeat_task = self._heartbeat_task
        self._heartbeat_task = None
        if heartbeat_task is not None:
            heartbeat_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await heartbeat_task

        for turn in list(self._turns.values()):
            if turn.task is not None:
                turn.task.cancel()
        tasks = list(self._tasks)
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)

        self._turns.clear()
        self._tasks.clear()
        with contextlib.suppress(Exception):
            await self.websocket.close(code=1000)
        logger.info(
            "WS 连接清理完成 connectionId=%s character=%s",
            self.connection_id,
            self.character_id,
        )

    async def send_error_safely(
        self,
        trace_id: str,
        code: ErrorCode,
        message: str,
        *,
        retryable: bool,
    ) -> None:
        """错误消息发送失败（连接已断等）只记 debug，不影响清理。"""
        try:
            await self.send(
                ErrorMessage(
                    type="error",
                    payload=ErrorPayload(code=code, message=message, retryable=retryable),
                ),
                trace_id,
            )
        except Exception:
            logger.debug(
                "WS 错误消息发送失败（连接可能已断开） connectionId=%s traceId=%s",
                self.connection_id,
                trace_id,
                exc_info=True,
            )

    async def _guarded(self, coroutine: Coroutine[Any, Any, None], trace_id: str) -> None:
        """后台 turn 任务包装：未捕获异常转 internal_error，取消原样向上抛。"""
        try:
            await coroutine
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception(
                "WS 后台任务异常 connectionId=%s traceId=%s",
                self.connection_id,
                trace_id,
            )
            await self.send_error_safely(
                trace_id,
                ErrorCode.INTERNAL_ERROR,
                INTERNAL_ERROR_TEXT,
                retryable=False,
            )
