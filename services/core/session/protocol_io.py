"""WS 线上格式的编解码：JSON 帧、信封级 traceId、错误/心跳序列化。

与 T1-1a 的 schema 的边界（重要）：

- 协议消息仍是 ``{"type": ..., "payload": {...}}``，本模块不改 ``protocol/`` 模型。
- ``traceId`` 是**传输/排障元数据**，放在信封顶层（``{"type", "payload", "traceId"}``），
  不放进 payload；入站时在调用 ``parse_client_message()`` 前摘除，避免被
  ``extra="forbid"`` 误判为业务字段。
- 客户端可自带 ``traceId``（便于端到端串联），否则服务端生成；同一条入站消息
  的响应/错误回带同一个值，同一 turn 的 ``chat.delta`` / ``chat.done`` 共用
  ``chat.send`` 的 traceId。
- ``ping`` / ``pong`` 是 §8 之外的传输心跳帧，不是业务消息，也不经过协议解析。
"""

from __future__ import annotations

import json
import uuid
from typing import Any

from protocol import ErrorCode, ProtocolError, ServerToClientMessage
from protocol.parsing import message_to_dict

#: 传输心跳帧类型（协议 §8 未定义，只用于连接保活）。
TRANSPORT_PING = "ping"
TRANSPORT_PONG = "pong"
TRANSPORT_FRAME_TYPES = frozenset({TRANSPORT_PING, TRANSPORT_PONG})

#: traceId 允许的最大长度；超长值不截断，直接按协议错误处理，避免日志膨胀。
MAX_TRACE_ID_LENGTH = 128


def new_trace_id() -> str:
    """生成入站消息的 traceId（32 位十六进制，无第三方依赖）。"""
    return uuid.uuid4().hex


def new_turn_id() -> str:
    """生成一回合的 turnId；客户端从首个 ``chat.delta`` / ``chat.done`` 获得。"""
    return f"turn-{uuid.uuid4().hex}"


def new_message_id() -> str:
    """生成助手消息 ID 的桩实现；T2-2 接入持久化后由 messages 表主键替换。"""
    return f"msg-{uuid.uuid4().hex}"


def decode_frame(raw: str | bytes) -> dict[str, Any]:
    """把入站帧解码为 JSON 对象；失败抛 ``ProtocolError(protocol_error)``。"""
    if isinstance(raw, bytes):
        try:
            raw = raw.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise ProtocolError(
                f"WS 帧不是合法 UTF-8: {exc}", code=ErrorCode.PROTOCOL_ERROR
            ) from exc

    try:
        data = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise ProtocolError(
            f"JSON 解析失败: {exc.msg}（第 {exc.lineno} 行第 {exc.colno} 列）",
            code=ErrorCode.PROTOCOL_ERROR,
        ) from exc

    if not isinstance(data, dict):
        raise ProtocolError(
            f"消息必须是 JSON 对象，收到 {type(data).__name__}",
            code=ErrorCode.PROTOCOL_ERROR,
        )
    return data


def resolve_trace_id(frame: dict[str, Any]) -> str:
    """取客户端自带的 traceId；缺失则生成，格式非法则报协议错误。

    显式 ``null`` 视为未提供（便于前端统一序列化）。不修改 ``frame``。
    """
    value = frame.get("traceId")
    if value is None:
        return new_trace_id()
    if not isinstance(value, str):
        raise ProtocolError("traceId 必须是字符串", code=ErrorCode.PROTOCOL_ERROR)
    if not value.strip():
        raise ProtocolError("traceId 不能为空白字符串", code=ErrorCode.PROTOCOL_ERROR)
    if len(value) > MAX_TRACE_ID_LENGTH:
        raise ProtocolError(
            f"traceId 长度不能超过 {MAX_TRACE_ID_LENGTH}", code=ErrorCode.PROTOCOL_ERROR
        )
    return value


def encode_server_message(message: ServerToClientMessage, trace_id: str) -> dict[str, Any]:
    """把 S→C 消息模型序列化为线上信封，并附加 envelope 级 traceId。"""
    return {**message_to_dict(message), "traceId": trace_id}


def encode_transport_frame(frame_type: str, trace_id: str) -> dict[str, str]:
    """序列化传输心跳帧（§8 之外，仅连接层使用）。"""
    return {"type": frame_type, "traceId": trace_id}
