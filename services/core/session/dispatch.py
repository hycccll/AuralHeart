"""WS 入站帧收发与按 type 分发（T-S2 拆分）。

- 接收帧：静默超时走 ``session.heartbeat.close_for_silence``，其余刷新活跃时间；
- 传输帧：``ping`` 回 ``pong``，``pong`` 只刷新活跃时间；
- 协议帧：``parse_client_message`` 后按 ``HandlerRegistry`` 分发；
- 错误：解析/校验失败回 ``protocol_error``，未注册回 ``unknown_message``，
  handler 异常回脱敏 ``internal_error``（traceback 只进本地日志）。

连接状态/发送/清理在 ``session.connection``；本模块只做收帧与分发。
"""

from __future__ import annotations

import asyncio
import logging
from time import monotonic
from typing import TYPE_CHECKING, Any

from fastapi import WebSocketDisconnect
from pydantic import BaseModel

from protocol import ErrorCode, ProtocolError
from protocol.parsing import parse_client_message
from session import heartbeat
from session.errors import SessionError
from session.protocol_io import (
    TRANSPORT_PING,
    TRANSPORT_PONG,
    decode_frame,
    new_trace_id,
    resolve_trace_id,
)
from session.registry import MessageContext

if TYPE_CHECKING:
    from session.connection import ClientSession

logger = logging.getLogger(__name__)

#: handler 内部异常回给客户端的固定文案（不含异常文本，避免泄漏路径/实现细节）。
INTERNAL_ERROR_TEXT = "服务端内部错误，请稍后重试"


async def serve(session: ClientSession) -> None:
    """连接主循环：逐帧接收→处理，异常/断开统一映射，清理由调用方负责。"""
    try:
        while not session.closed:
            frame = await receive_frame(session)
            if frame is None:
                break
            await handle_frame(session, frame)
    except WebSocketDisconnect:
        logger.info("WS 客户端断开 connectionId=%s", session.connection_id)
    except Exception:
        # 连接级未预期异常：日志留全栈，客户端只拿通用错误（若连接仍可写）。
        logger.exception("WS 连接循环异常 connectionId=%s", session.connection_id)
        await session.send_error_safely(
            new_trace_id(),
            ErrorCode.INTERNAL_ERROR,
            INTERNAL_ERROR_TEXT,
            retryable=False,
        )


async def receive_frame(session: ClientSession) -> dict[str, Any] | None:
    """收一帧；静默超时则 close 并返回 None。"""
    remaining = session.config.heartbeat_timeout_s - (monotonic() - session.last_inbound)
    if remaining <= 0:
        await heartbeat.close_for_silence(session)
        return None
    try:
        message = await asyncio.wait_for(session.websocket.receive(), timeout=remaining)
    except TimeoutError:
        await heartbeat.close_for_silence(session)
        return None

    if message.get("type") == "websocket.disconnect":
        return None
    session.last_inbound = monotonic()
    return dict(message)


async def handle_frame(session: ClientSession, message: dict[str, Any]) -> None:
    """把 ASGI 帧还原为文本/字节并交给协议处理。"""
    text = message.get("text")
    raw: str | bytes
    if isinstance(text, str):
        raw = text
    else:
        data = message.get("bytes")
        if not isinstance(data, (bytes, bytearray)):
            await session.send_error_safely(
                new_trace_id(),
                ErrorCode.PROTOCOL_ERROR,
                "WS 帧缺少 text/bytes，无法解析为协议消息",
                retryable=False,
            )
            return
        raw = bytes(data)

    if len(raw) > session.config.max_message_chars:
        await session.send_error_safely(
            new_trace_id(),
            ErrorCode.PROTOCOL_ERROR,
            f"消息超过上限 {session.config.max_message_chars} 字符/字节",
            retryable=False,
        )
        return

    await handle_raw(session, raw)


async def handle_raw(session: ClientSession, raw: str | bytes) -> None:
    """解码 JSON、处理传输心跳、解析协议消息并分发。"""
    trace_id = new_trace_id()
    try:
        frame = decode_frame(raw)
        frame_type = frame.get("type")
        if frame_type == TRANSPORT_PING:
            trace_id = resolve_trace_id(frame)
            await session.send_transport(TRANSPORT_PONG, trace_id)
            return
        if frame_type == TRANSPORT_PONG:
            # 客户端对服务端心跳的回应：活跃时间已在 receive_frame 刷新。
            return

        trace_id = resolve_trace_id(frame)
        # traceId 是传输元数据，不进入 protocol 模型（信封 extra="forbid"）。
        frame.pop("traceId", None)
        parsed = parse_client_message(frame)
    except ProtocolError as exc:
        logger.info(
            "WS 协议错误 connectionId=%s traceId=%s code=%s",
            session.connection_id,
            trace_id,
            exc.code.value,
        )
        await session.send_error_safely(trace_id, exc.code, exc.message, retryable=False)
        return

    await dispatch_message(session, parsed, trace_id)


async def dispatch_message(session: ClientSession, message: BaseModel, trace_id: str) -> None:
    """按消息 type 找 handler；未注册/校验失败/异常都映射为可读 error。"""
    msg_type = str(getattr(message, "type", ""))
    handler = session.registry.handler_for(msg_type)
    if handler is None:
        await session.send_error_safely(
            trace_id,
            ErrorCode.UNKNOWN_MESSAGE,
            f"服务端尚未实现消息类型 {msg_type!r}",
            retryable=False,
        )
        return

    context = MessageContext(session, message, trace_id)
    try:
        await handler(context, message)
    except SessionError as exc:
        logger.info(
            "WS 会话错误 connectionId=%s traceId=%s type=%s code=%s",
            session.connection_id,
            trace_id,
            msg_type,
            exc.code.value,
        )
        await session.send_error_safely(trace_id, exc.code, exc.message, retryable=exc.retryable)
    except ProtocolError as exc:
        logger.info(
            "WS 协议错误 connectionId=%s traceId=%s type=%s code=%s",
            session.connection_id,
            trace_id,
            msg_type,
            exc.code.value,
        )
        await session.send_error_safely(trace_id, exc.code, exc.message, retryable=False)
    except Exception:
        logger.exception(
            "WS handler 异常 connectionId=%s traceId=%s type=%s",
            session.connection_id,
            trace_id,
            msg_type,
        )
        await session.send_error_safely(
            trace_id,
            ErrorCode.INTERNAL_ERROR,
            INTERNAL_ERROR_TEXT,
            retryable=False,
        )
