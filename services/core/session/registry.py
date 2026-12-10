"""可注册的消息处理器：按 ``type`` 分发，与连接/传输细节解耦。

后续任务（T2-2 agent、T4-8 记忆管理、T7-2a 设置）只需：

    registry.register("chat.send", my_handler)

handler 签名 ``async def handler(ctx: MessageContext, message: BaseModel) -> None``，
通过 ``ctx`` 回发消息/取 traceId/访问连接状态；抛 ``SessionError`` 即映射为
对应 ``error.code``，抛其他异常一律按 ``internal_error`` 脱敏处理。
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import TYPE_CHECKING

from pydantic import BaseModel

from protocol import (
    CLIENT_MESSAGE_TYPES,
    ErrorCode,
    ErrorMessage,
    ErrorPayload,
    ServerToClientMessage,
)

if TYPE_CHECKING:
    from session.ws import ClientSession

Handler = Callable[["MessageContext", BaseModel], Awaitable[None]]


class MessageContext:
    """一次入站消息的处理上下文。"""

    __slots__ = ("message", "session", "trace_id")

    def __init__(self, session: ClientSession, message: BaseModel, trace_id: str) -> None:
        self.session = session
        self.message = message
        self.trace_id = trace_id

    async def send(self, message: ServerToClientMessage, *, trace_id: str | None = None) -> None:
        """回发一条 S→C 消息；默认使用本条入站消息的 traceId。"""
        await self.session.send(message, trace_id if trace_id is not None else self.trace_id)

    async def send_error(
        self,
        code: ErrorCode,
        message: str,
        *,
        retryable: bool = False,
        trace_id: str | None = None,
    ) -> None:
        """回发 §8 ``error`` 消息（不传 traceId 时用本条入站消息的 traceId）。"""
        await self.send(
            ErrorMessage(
                type="error",
                payload=ErrorPayload(code=code, message=message, retryable=retryable),
            ),
            trace_id=trace_id,
        )


class HandlerRegistry:
    """按消息类型注册 handler；每个类型最多一个，重复注册显式报错。"""

    def __init__(self) -> None:
        self._handlers: dict[str, Handler] = {}

    def register(self, msg_type: str, handler: Handler) -> None:
        """注册处理器；未知协议类型或重复注册都抛 ``ValueError``（尽早发现拼写错误）。"""
        if msg_type not in CLIENT_MESSAGE_TYPES:
            raise ValueError(f"未知的 C→S 消息类型 {msg_type!r}")
        if msg_type in self._handlers:
            raise ValueError(f"消息类型 {msg_type!r} 已注册 handler")
        self._handlers[msg_type] = handler

    def handler_for(self, msg_type: str) -> Handler | None:
        """取 handler；未注册返回 ``None``（由 WS 层回 ``unknown_message``）。"""
        return self._handlers.get(msg_type)

    def registered_types(self) -> tuple[str, ...]:
        """已注册的消息类型（保持注册顺序，便于日志/调试）。"""
        return tuple(self._handlers)
