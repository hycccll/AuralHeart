"""协议解析/序列化入口：把线上 JSON 转成 pydantic 消息，并给出可读错误。

WebSocket 服务端（T1-2）和前端契约测试都应通过这里解析，避免各处重复处理
``type`` 缺失、未知消息、字段缺失等分支。
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from typing import Any

from pydantic import BaseModel, TypeAdapter, ValidationError

from protocol.messages import (
    ALL_MESSAGE_TYPES,
    CLIENT_MESSAGE_TYPES,
    MESSAGE_DIRECTIONS,
    SERVER_MESSAGE_TYPES,
    ClientMessage,
    Direction,
    ErrorCode,
    Message,
    ServerMessage,
)


class ProtocolError(ValueError):
    """协议解析/校验失败；``code`` 可直接用于回给客户端的 ``error`` 消息。"""

    def __init__(
        self,
        message: str,
        *,
        code: ErrorCode = ErrorCode.PROTOCOL_ERROR,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.code = code

    def as_error_payload(self, *, retryable: bool = False) -> dict[str, Any]:
        """转成 §8 ``error`` 载荷，便于 WS 层直接下发。"""
        return {
            "code": self.code.value,
            "message": self.message,
            "retryable": retryable,
        }


_CLIENT_ADAPTER: TypeAdapter[Any] = TypeAdapter(ClientMessage)
_SERVER_ADAPTER: TypeAdapter[Any] = TypeAdapter(ServerMessage)
_MESSAGE_ADAPTER: TypeAdapter[Any] = TypeAdapter(Message)


def parse_client_message(raw: str | bytes | Mapping[str, Any]) -> BaseModel:
    """解析 C→S 消息；S→C 消息会被视为方向错误。"""
    return _parse(raw, Direction.CLIENT_TO_SERVER)


def parse_server_message(raw: str | bytes | Mapping[str, Any]) -> BaseModel:
    """解析 S→C 消息；C→S 消息会被视为方向错误。"""
    return _parse(raw, Direction.SERVER_TO_CLIENT)


def parse_message(raw: str | bytes | Mapping[str, Any]) -> BaseModel:
    """按 ``type`` 自动识别方向并解析消息。"""
    return _parse(raw, None)


def dump_message(message: BaseModel) -> str:
    """序列化为 JSON 文本；省略值为 None 的可选字段（如 chat.send.attachments）。"""
    return message.model_dump_json(exclude_none=True)


def message_to_dict(message: BaseModel) -> dict[str, Any]:
    """序列化为 JSON 兼容 dict（camelCase 键，省略 None）。"""
    return message.model_dump(mode="json", exclude_none=True)


def _parse(
    raw: str | bytes | Mapping[str, Any],
    expected: Direction | None,
) -> BaseModel:
    data = _load_object(raw)
    msg_type = data.get("type")

    if msg_type is None:
        legal = _legal_types(expected)
        raise ProtocolError(
            f"消息缺少必填字段 type；合法类型: {legal}",
            code=ErrorCode.PROTOCOL_ERROR,
        )
    if not isinstance(msg_type, str) or not msg_type:
        raise ProtocolError(
            f"消息字段 type 必须是非空字符串，收到 {msg_type!r}",
            code=ErrorCode.PROTOCOL_ERROR,
        )

    actual_direction = MESSAGE_DIRECTIONS.get(msg_type)
    if actual_direction is None:
        raise ProtocolError(
            f"未知消息类型 {msg_type!r}；合法类型: {_legal_types(expected)}",
            code=ErrorCode.UNKNOWN_MESSAGE,
        )
    if expected is not None and actual_direction is not expected:
        raise ProtocolError(
            f"消息方向错误：{msg_type!r} 是 {actual_direction.value} 消息，"
            f"当前解析器只接受 {expected.value} 消息（{_legal_types(expected)}）",
            code=ErrorCode.PROTOCOL_ERROR,
        )

    adapter = _adapter_for(expected)
    try:
        return adapter.validate_python(data)
    except ValidationError as exc:
        raise ProtocolError(
            f"消息 {msg_type!r} 校验失败: {_format_validation_error(exc)}",
            code=ErrorCode.PROTOCOL_ERROR,
        ) from exc


def _load_object(raw: str | bytes | Mapping[str, Any]) -> dict[str, Any]:
    if isinstance(raw, (bytes, bytearray)):
        try:
            raw = bytes(raw).decode("utf-8")
        except UnicodeDecodeError as exc:
            raise ProtocolError(
                f"消息不是合法 UTF-8: {exc}", code=ErrorCode.PROTOCOL_ERROR
            ) from exc

    if isinstance(raw, str):
        try:
            data = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise ProtocolError(
                f"JSON 解析失败: {exc.msg}（第 {exc.lineno} 行第 {exc.colno} 列）",
                code=ErrorCode.PROTOCOL_ERROR,
            ) from exc
    elif isinstance(raw, Mapping):
        data = dict(raw)
    else:
        raise ProtocolError(
            f"消息必须是 JSON 对象或 JSON 文本，收到 {type(raw).__name__}",
            code=ErrorCode.PROTOCOL_ERROR,
        )

    if not isinstance(data, dict):
        raise ProtocolError(
            f"消息必须是 JSON 对象，收到 {type(data).__name__}",
            code=ErrorCode.PROTOCOL_ERROR,
        )
    return data


def _adapter_for(expected: Direction | None) -> TypeAdapter[Any]:
    if expected is Direction.CLIENT_TO_SERVER:
        return _CLIENT_ADAPTER
    if expected is Direction.SERVER_TO_CLIENT:
        return _SERVER_ADAPTER
    return _MESSAGE_ADAPTER


def _legal_types(expected: Direction | None) -> str:
    if expected is Direction.CLIENT_TO_SERVER:
        types = CLIENT_MESSAGE_TYPES
    elif expected is Direction.SERVER_TO_CLIENT:
        types = SERVER_MESSAGE_TYPES
    else:
        types = ALL_MESSAGE_TYPES
    return ", ".join(types)


def _format_validation_error(exc: ValidationError) -> str:
    """把 pydantic 错误压成一行可读中文，保留字段路径。"""
    details: list[str] = []
    for error in exc.errors():
        location = ".".join(str(part) for part in error["loc"])
        error_type = error["type"]
        if error_type == "missing":
            reason = "缺少必填字段"
        elif error_type == "extra_forbidden":
            reason = "不允许的字段（§8 未定义）"
        elif error_type == "literal_error":
            reason = f"取值必须为 {error.get('expected', '指定 Literal')}"
        elif error_type == "string_too_short":
            reason = "字符串不能为空"
        else:
            reason = error["msg"]
        details.append(f"{location}: {reason}")
    return "；".join(details)
