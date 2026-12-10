"""WS 会话层（T1-2）：连接生命周期、心跳、消息分发、错误映射与 traceId。

职责边界：

- 只做传输/会话：把 §8 的 C→S 消息分发到可注册的 handler，把 handler 的
  S→C 消息写回连接；业务链路（模型、记忆、意图）不在本包内。
- ``protocol/`` 的 pydantic 模型是唯一 schema 来源，本包不改模型；``traceId``
  作为传输元数据附加在信封顶层，心跳帧是 §8 之外的传输帧（见 ``session.ws``）。
"""

from __future__ import annotations

from session.errors import SessionError
from session.protocol_io import (
    decode_frame,
    encode_server_message,
    encode_transport_frame,
    new_message_id,
    new_trace_id,
    new_turn_id,
    resolve_trace_id,
)
from session.registry import Handler, HandlerRegistry, MessageContext
from session.ws import ClientSession, ServerConfig, WebSocketEndpoint

__all__ = [
    "ClientSession",
    "Handler",
    "HandlerRegistry",
    "MessageContext",
    "ServerConfig",
    "SessionError",
    "WebSocketEndpoint",
    "decode_frame",
    "encode_server_message",
    "encode_transport_frame",
    "new_message_id",
    "new_trace_id",
    "new_turn_id",
    "resolve_trace_id",
]
