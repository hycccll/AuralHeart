"""WS 服务端（T1-2）：连接生命周期、心跳、按 type 分发、错误码与 traceId。

策略（写死在代码注释里，便于后续任务遵守）：

**握手**
- 连接建立后第一条业务消息必须是 ``session.open``；未握手就发 ``chat.send`` /
  ``chat.cancel`` 一律回 ``protocol_error``。
- §8 没有 ``session.opened`` 成功 ack（docs/协议消息说明.md §6-4），所以成功
  不回消息，客户端以“未收到 error”为成功；失败回 ``error``。
- 同一连接重复 open：characterId 相同则幂等（可更新 contextWindowTokens），
  不同则 ``protocol_error``（P0 单连接单角色）。

**心跳与静默断开**
- 应用层心跳使用 §8 之外的传输帧 ``{"type":"ping"|"pong","traceId":...}``；
  WebSocket 协议级 ping/pong 由 uvicorn 处理，这里对齐前端可观测的应用层心跳。
- 服务端每 ``heartbeat_interval_s``（默认 20s）发一次 ``ping``；客户端回
  ``pong`` 或发送任意帧都刷新活跃时间（业务消息也算保活）。
- 超过 ``heartbeat_timeout_s``（默认 60s）没有任何入站帧 → 服务端主动
  ``close(1001)``，客户端可重连后重新 ``session.open``。
- 收到 ``ping`` 回 ``pong``（回带同一 traceId）；收到 ``pong`` 只刷新活跃时间。

**分发与错误**
- 协议解析失败 → ``protocol_error``；未知 type → ``unknown_message``；已实现
  但未注册 handler 的协议类型 → ``unknown_message`` + “尚未实现”说明。
- 未握手发业务消息、取消不存在回合、规则校验失败分别映射到
  ``protocol_error`` / ``not_found`` / ``protocol_error``；handler 的其他异常
  一律 ``internal_error``，只回通用文案，traceback 只进本地日志。
- 每条入站消息分配 traceId（客户端带合法 traceId 则沿用），对应响应/错误回带
  同一 traceId；同一 turn 的 ``chat.delta`` / ``chat.done`` 共用 ``chat.send``
  的 traceId。

**清理**
- 客户端断开/静默超时/连接异常都走同一个 ``_shutdown``：取消心跳任务、取消
  所有进行中的 turn、清空会话与任务集合；重连是全新连接，需重新握手。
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

from fastapi import WebSocket, WebSocketDisconnect
from pydantic import BaseModel

from protocol import ErrorCode, ErrorMessage, ErrorPayload, ProtocolError, ServerToClientMessage
from protocol.parsing import parse_client_message
from session.errors import SessionError
from session.protocol_io import (
    TRANSPORT_PING,
    TRANSPORT_PONG,
    decode_frame,
    encode_server_message,
    encode_transport_frame,
    new_trace_id,
    new_turn_id,
    resolve_trace_id,
)
from session.registry import HandlerRegistry, MessageContext

logger = logging.getLogger(__name__)

#: handler 内部异常回给客户端的固定文案（不含异常文本，避免泄漏路径/实现细节）。
_INTERNAL_ERROR_TEXT = "服务端内部错误，请稍后重试"


if TYPE_CHECKING:
    from session.chat import ChatRuntime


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
        if self.max_message_chars <= 0:
            raise ValueError("max_message_chars 必须大于 0")


@dataclass(slots=True)
class Turn:
    """一个聊天回合的运行时状态；turnId 由服务端生成并从首个 delta 下发。"""

    turn_id: str
    trace_id: str
    task: asyncio.Task[None] | None = None


class ClientSession:
    """单条 WS 连接的会话状态与消息循环。"""

    def __init__(
        self,
        websocket: WebSocket,
        registry: HandlerRegistry,
        config: ServerConfig,
        chat_runtime: ChatRuntime | None = None,
    ) -> None:
        self._websocket = websocket
        self._registry = registry
        self.config = config
        #: T2-6 聊天运行时（读设置 → ModelProvider）；None 时 chat.send 回可读错误。
        self.chat_runtime = chat_runtime
        self.connection_id = f"ws-{uuid.uuid4().hex[:12]}"
        self.character_id: str | None = None
        self.context_window_tokens: int | None = None

        self._turns: dict[str, Turn] = {}
        self._tasks: set[asyncio.Task[None]] = set()
        self._send_lock = asyncio.Lock()
        self._closed = False
        self._shutdown_done = False
        self._last_inbound = time.monotonic()
        self._heartbeat_task: asyncio.Task[None] | None = None

    @property
    def opened(self) -> bool:
        """是否已完成 ``session.open``。"""
        return self.character_id is not None

    def bind(self, character_id: str, context_window_tokens: int) -> None:
        """记录握手成功后的连接级会话信息。"""
        self.character_id = character_id
        self.context_window_tokens = context_window_tokens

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
        if self._closed:
            return
        frame = encode_server_message(message, trace_id)
        async with self._send_lock:
            if self._closed:
                return
            await self._websocket.send_json(frame)

    async def run(self) -> None:
        """连接主循环：accept → 心跳任务 → 逐帧处理 → 统一清理。"""
        await self._websocket.accept()
        self._last_inbound = time.monotonic()
        self._heartbeat_task = asyncio.create_task(self._heartbeat_loop())
        logger.info("WS 连接建立 connectionId=%s", self.connection_id)

        try:
            while not self._closed:
                frame = await self._receive_message()
                if frame is None:
                    break
                await self._handle_message(frame)
        except WebSocketDisconnect:
            logger.info("WS 客户端断开 connectionId=%s", self.connection_id)
        except Exception:
            # 连接级未预期异常：日志留全栈，客户端只拿通用错误（若连接仍可写）。
            logger.exception("WS 连接循环异常 connectionId=%s", self.connection_id)
            await self._safe_send_error(
                new_trace_id(),
                ErrorCode.INTERNAL_ERROR,
                _INTERNAL_ERROR_TEXT,
                retryable=False,
            )
        finally:
            await self._shutdown()

    # ------------------------------------------------------------------
    # 入站帧
    # ------------------------------------------------------------------

    async def _receive_message(self) -> dict[str, Any] | None:
        """收一帧；静默超时则 close(1001) 并返回 None。"""
        remaining = self.config.heartbeat_timeout_s - (time.monotonic() - self._last_inbound)
        if remaining <= 0:
            await self._close_for_silence()
            return None
        try:
            message = await asyncio.wait_for(self._websocket.receive(), timeout=remaining)
        except TimeoutError:
            await self._close_for_silence()
            return None

        if message.get("type") == "websocket.disconnect":
            return None
        self._last_inbound = time.monotonic()
        return dict(message)

    async def _handle_message(self, message: dict[str, Any]) -> None:
        """把 ASGI 帧还原为文本/字节并交给协议处理。"""
        text = message.get("text")
        raw: str | bytes
        if isinstance(text, str):
            raw = text
        else:
            data = message.get("bytes")
            if not isinstance(data, (bytes, bytearray)):
                await self._safe_send_error(
                    new_trace_id(),
                    ErrorCode.PROTOCOL_ERROR,
                    "WS 帧缺少 text/bytes，无法解析为协议消息",
                    retryable=False,
                )
                return
            raw = bytes(data)

        if len(raw) > self.config.max_message_chars:
            await self._safe_send_error(
                new_trace_id(),
                ErrorCode.PROTOCOL_ERROR,
                f"消息超过上限 {self.config.max_message_chars} 字符/字节",
                retryable=False,
            )
            return

        await self._handle_raw(raw)

    async def _handle_raw(self, raw: str | bytes) -> None:
        """解码 JSON、处理传输心跳、解析协议消息并分发。"""
        trace_id = new_trace_id()
        try:
            frame = decode_frame(raw)
            frame_type = frame.get("type")
            if frame_type == TRANSPORT_PING:
                trace_id = resolve_trace_id(frame)
                await self._send_transport(TRANSPORT_PONG, trace_id)
                return
            if frame_type == TRANSPORT_PONG:
                # 客户端对服务端心跳的回应：活跃时间已在 _receive_message 刷新。
                return

            trace_id = resolve_trace_id(frame)
            # traceId 是传输元数据，不进入 protocol 模型（信封 extra="forbid"）。
            frame.pop("traceId", None)
            parsed = parse_client_message(frame)
        except ProtocolError as exc:
            logger.info(
                "WS 协议错误 connectionId=%s traceId=%s code=%s",
                self.connection_id,
                trace_id,
                exc.code.value,
            )
            await self._safe_send_error(trace_id, exc.code, exc.message, retryable=False)
            return

        await self._dispatch(parsed, trace_id)

    # ------------------------------------------------------------------
    # 分发
    # ------------------------------------------------------------------

    async def _dispatch(self, message: BaseModel, trace_id: str) -> None:
        msg_type = str(getattr(message, "type", ""))
        handler = self._registry.handler_for(msg_type)
        if handler is None:
            await self._safe_send_error(
                trace_id,
                ErrorCode.UNKNOWN_MESSAGE,
                f"服务端尚未实现消息类型 {msg_type!r}",
                retryable=False,
            )
            return

        context = MessageContext(self, message, trace_id)
        try:
            await handler(context, message)
        except SessionError as exc:
            logger.info(
                "WS 会话错误 connectionId=%s traceId=%s type=%s code=%s",
                self.connection_id,
                trace_id,
                msg_type,
                exc.code.value,
            )
            await self._safe_send_error(trace_id, exc.code, exc.message, retryable=exc.retryable)
        except ProtocolError as exc:
            logger.info(
                "WS 协议错误 connectionId=%s traceId=%s type=%s code=%s",
                self.connection_id,
                trace_id,
                msg_type,
                exc.code.value,
            )
            await self._safe_send_error(trace_id, exc.code, exc.message, retryable=False)
        except Exception:
            logger.exception(
                "WS handler 异常 connectionId=%s traceId=%s type=%s",
                self.connection_id,
                trace_id,
                msg_type,
            )
            await self._safe_send_error(
                trace_id,
                ErrorCode.INTERNAL_ERROR,
                _INTERNAL_ERROR_TEXT,
                retryable=False,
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
            await self._safe_send_error(
                trace_id,
                ErrorCode.INTERNAL_ERROR,
                _INTERNAL_ERROR_TEXT,
                retryable=False,
            )

    # ------------------------------------------------------------------
    # 心跳与关闭
    # ------------------------------------------------------------------

    async def _heartbeat_loop(self) -> None:
        """服务端保活：周期性发 ping；发送失败说明连接已坏，主动关闭。"""
        try:
            while not self._closed:
                await asyncio.sleep(self.config.heartbeat_interval_s)
                if self._closed:
                    return
                await self._send_transport(TRANSPORT_PING, new_trace_id())
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.info("WS 心跳发送失败，主动关闭 connectionId=%s", self.connection_id)
            await self._close_quietly(1011, "heartbeat send failed")

    async def _send_transport(self, frame_type: str, trace_id: str) -> None:
        """发送 §8 之外的传输心跳帧。"""
        if self._closed:
            return
        frame = encode_transport_frame(frame_type, trace_id)
        async with self._send_lock:
            if self._closed:
                return
            await self._websocket.send_json(frame)

    async def _close_for_silence(self) -> None:
        logger.info(
            "WS 静默超时（%.1fs 无入站帧），主动断开 connectionId=%s",
            self.config.heartbeat_timeout_s,
            self.connection_id,
        )
        await self._close_quietly(
            self.config.silence_close_code,
            "heartbeat timeout",
        )

    async def _close_quietly(self, code: int, reason: str) -> None:
        self._closed = True
        with contextlib.suppress(Exception):
            await self._websocket.close(code=code, reason=reason)

    async def _shutdown(self) -> None:
        """统一清理：心跳、进行中的 turn、任务集合与连接对象。"""
        if self._shutdown_done:
            return
        self._shutdown_done = True
        self._closed = True

        heartbeat = self._heartbeat_task
        self._heartbeat_task = None
        if heartbeat is not None:
            heartbeat.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await heartbeat

        for turn in list(self._turns.values()):
            if turn.task is not None:
                turn.task.cancel()
        tasks = list(self._tasks)
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)

        self._turns.clear()
        self._tasks.clear()
        with contextlib.suppress(Exception):
            await self._websocket.close(code=1000)
        logger.info(
            "WS 连接清理完成 connectionId=%s character=%s",
            self.connection_id,
            self.character_id,
        )

    async def _safe_send_error(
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


class WebSocketEndpoint:
    """把注册表、配置与聊天运行时绑定到 FastAPI 的 WS 路由。"""

    def __init__(
        self,
        registry: HandlerRegistry,
        config: ServerConfig | None = None,
        chat_runtime: ChatRuntime | None = None,
    ) -> None:
        self.registry = registry
        self.config = config if config is not None else ServerConfig()
        self.chat_runtime = chat_runtime

    async def handle(self, websocket: WebSocket) -> None:
        session = ClientSession(websocket, self.registry, self.config, self.chat_runtime)
        await session.run()
