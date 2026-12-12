"""协议公共类型：方向、消息模型基类、错误码与信封方向基类。

属于 T-S1 拆分后的共享层：``c2s`` / ``s2c`` 两个消息族都只依赖这里；本模块不
导入任何具体消息，避免循环依赖。
"""

from __future__ import annotations

from enum import StrEnum
from typing import ClassVar

from pydantic import BaseModel, ConfigDict


class Direction(StrEnum):
    """消息方向（仅用于分组/校验，不进入线上信封）。"""

    CLIENT_TO_SERVER = "c2s"
    SERVER_TO_CLIENT = "s2c"


class ProtocolModel(BaseModel):
    """协议模型基类：默认拒绝 §8 未定义的字段，尽早暴露拼写/版本不一致。"""

    model_config = ConfigDict(extra="forbid")


class ErrorCode(StrEnum):
    """`error.code` 枚举。

    至少覆盖：协议错误、未知消息、模型不可用、工具超时、取消、内部错误。
    """

    PROTOCOL_ERROR = "protocol_error"
    UNKNOWN_MESSAGE = "unknown_message"
    MODEL_UNAVAILABLE = "model_unavailable"
    TOOL_TIMEOUT = "tool_timeout"
    CANCELLED = "cancelled"
    INTERNAL_ERROR = "internal_error"
    # 以下为 §8 未列举、但设计 §11 与后续任务需要的通用错误：
    NOT_FOUND = "not_found"
    INVALID_SETTINGS = "invalid_settings"
    STORAGE_ERROR = "storage_error"


class ClientToServerMessage(ProtocolModel):
    """C→S 消息基类（direction 仅类属性，不序列化）。"""

    direction: ClassVar[Direction] = Direction.CLIENT_TO_SERVER


class ServerToClientMessage(ProtocolModel):
    """S→C 消息基类（direction 仅类属性，不序列化）。"""

    direction: ClassVar[Direction] = Direction.SERVER_TO_CLIENT
