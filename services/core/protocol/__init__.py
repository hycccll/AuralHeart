"""聆心通信协议（P0）：pydantic v2 消息模型、解析入口与 schema 生成器。

T-S1 按消息族拆分（文件见 ``protocol.common`` / ``protocol.c2s`` /
``protocol.s2c``），本模块负责汇总与对外导出：

- 各条消息模型（``SessionOpen`` … ``ErrorMessage``）与共享类型（``Direction`` /
  ``ErrorCode`` / ``ProtocolModel``）原样 re-export，调用方 import 不变；
- 汇总消息清单、type ↔ model 映射、方向元数据与判别联合（``ClientMessage`` /
  ``ServerMessage`` / ``Message``），并在导入时校验静态联合与模型清单不漂移；
- ``protocol/schema.json`` 由 ``protocol.generate`` 从本模块的 ``Message`` 生成。

§8 只写了用途、没有写载荷键的消息（``memory.list`` 等）使用允许额外字段的
payload 模型透传任意 JSON 对象，不臆造业务字段；待对应任务定稿后再收紧，见
``docs/协议消息说明.md`` 的「未定义/待定」一节。
"""

from __future__ import annotations

from typing import Annotated, get_args

from pydantic import BaseModel, Field

from protocol.c2s import (
    CLIENT_MESSAGE_MODELS,
    ActionDone,
    ActionDonePayload,
    ChatCancel,
    ChatCancelPayload,
    ChatSend,
    ChatSendPayload,
    ClientMessageUnion,
    MemoryDelete,
    MemoryDeletePayload,
    MemoryExport,
    MemoryExportPayload,
    MemoryList,
    MemoryListPayload,
    SessionOpen,
    SessionOpenPayload,
    SettingsGet,
    SettingsGetPayload,
    SettingsPatch,
    SettingsPatchPayload,
)
from protocol.common import (
    ClientToServerMessage,
    Direction,
    ErrorCode,
    ProtocolModel,
    ServerToClientMessage,
)
from protocol.s2c import (
    SERVER_MESSAGE_MODELS,
    ActionStart,
    ActionStartPayload,
    ChatDelta,
    ChatDeltaPayload,
    ChatDone,
    ChatDonePayload,
    EmotionState,
    EmotionUpdate,
    EmotionUpdatePayload,
    ErrorMessage,
    ErrorPayload,
    Feeling,
    MemoryDebug,
    MemoryDebugPayload,
    ServerMessageUnion,
    ToolStatus,
    ToolStatusPayload,
    WorldSnapshot,
    WorldSnapshotPayload,
)

MESSAGE_MODELS: tuple[type[BaseModel], ...] = (
    *CLIENT_MESSAGE_MODELS,
    *SERVER_MESSAGE_MODELS,
)


def _message_type(model_cls: type[BaseModel]) -> str:
    """从 ``type: Literal["..."]`` 注解取消息名，保证类型列表与模型不漂移。"""
    annotation = model_cls.model_fields["type"].annotation
    args = get_args(annotation)
    if len(args) != 1 or not isinstance(args[0], str):
        raise TypeError(f"{model_cls.__name__}.type 必须是单一 Literal 字符串")
    return args[0]


MESSAGE_TYPES_BY_MODEL: dict[type[BaseModel], str] = {
    model_cls: _message_type(model_cls) for model_cls in MESSAGE_MODELS
}
MODEL_BY_TYPE: dict[str, type[BaseModel]] = {
    msg_type: model_cls for model_cls, msg_type in MESSAGE_TYPES_BY_MODEL.items()
}

CLIENT_MESSAGE_TYPES: tuple[str, ...] = tuple(
    MESSAGE_TYPES_BY_MODEL[model_cls] for model_cls in CLIENT_MESSAGE_MODELS
)
SERVER_MESSAGE_TYPES: tuple[str, ...] = tuple(
    MESSAGE_TYPES_BY_MODEL[model_cls] for model_cls in SERVER_MESSAGE_MODELS
)
ALL_MESSAGE_TYPES: tuple[str, ...] = CLIENT_MESSAGE_TYPES + SERVER_MESSAGE_TYPES

MESSAGE_DIRECTIONS: dict[str, Direction] = {
    MESSAGE_TYPES_BY_MODEL[model_cls]: (
        Direction.CLIENT_TO_SERVER
        if issubclass(model_cls, ClientToServerMessage)
        else Direction.SERVER_TO_CLIENT
    )
    for model_cls in MESSAGE_MODELS
}

#: 按 type 判别的 C→S 信封联合，供 WS 服务端只接受客户端消息时使用。
ClientMessage = Annotated[
    ClientMessageUnion,
    Field(discriminator="type"),
]

#: 按 type 判别的 S→C 信封联合，供前端/测试只接受服务端消息时使用。
ServerMessage = Annotated[
    ServerMessageUnion,
    Field(discriminator="type"),
]

#: 按 type 判别的全量信封联合（自动识别方向）。
MessageUnion = ClientMessageUnion | ServerMessageUnion
Message = Annotated[
    MessageUnion,
    Field(discriminator="type"),
]


def _assert_union_matches(
    union: object,
    models: tuple[type[BaseModel], ...],
    label: str,
) -> None:
    """保证静态联合与运行时模型清单逐项、同序一致，防止两处清单漂移。"""
    members = get_args(union)
    if members != models:
        raise RuntimeError(f"{label} 的静态联合与模型清单不一致：{members!r} != {models!r}")


_assert_union_matches(ClientMessageUnion, CLIENT_MESSAGE_MODELS, "ClientMessage")
_assert_union_matches(ServerMessageUnion, SERVER_MESSAGE_MODELS, "ServerMessage")
_assert_union_matches(MessageUnion, MESSAGE_MODELS, "Message")

# 循环依赖处理：parsing 需要本模块汇总的联合/清单，必须等它们定义完再导入。
from protocol.parsing import (  # noqa: E402
    ProtocolError,
    dump_message,
    message_to_dict,
    parse_client_message,
    parse_message,
    parse_server_message,
)

__all__ = [
    "ALL_MESSAGE_TYPES",
    "CLIENT_MESSAGE_MODELS",
    "CLIENT_MESSAGE_TYPES",
    "MESSAGE_DIRECTIONS",
    "MESSAGE_MODELS",
    "MESSAGE_TYPES_BY_MODEL",
    "MODEL_BY_TYPE",
    "SERVER_MESSAGE_MODELS",
    "SERVER_MESSAGE_TYPES",
    "ActionDone",
    "ActionDonePayload",
    "ActionStart",
    "ActionStartPayload",
    "ChatCancel",
    "ChatCancelPayload",
    "ChatDelta",
    "ChatDeltaPayload",
    "ChatDone",
    "ChatDonePayload",
    "ChatSend",
    "ChatSendPayload",
    "ClientMessage",
    "ClientToServerMessage",
    "Direction",
    "EmotionState",
    "EmotionUpdate",
    "EmotionUpdatePayload",
    "ErrorCode",
    "ErrorMessage",
    "ErrorPayload",
    "Feeling",
    "MemoryDebug",
    "MemoryDebugPayload",
    "MemoryDelete",
    "MemoryDeletePayload",
    "MemoryExport",
    "MemoryExportPayload",
    "MemoryList",
    "MemoryListPayload",
    "Message",
    "ProtocolError",
    "ProtocolModel",
    "ServerMessage",
    "ServerToClientMessage",
    "SessionOpen",
    "SessionOpenPayload",
    "SettingsGet",
    "SettingsGetPayload",
    "SettingsPatch",
    "SettingsPatchPayload",
    "ToolStatus",
    "ToolStatusPayload",
    "WorldSnapshot",
    "WorldSnapshotPayload",
    "dump_message",
    "message_to_dict",
    "parse_client_message",
    "parse_message",
    "parse_server_message",
]
