"""协议注册表：汇总 c2s / s2c 的消息清单、方向元数据与按 type 判别的联合。

单独成模块，让 ``protocol.parsing`` 能直接导入聚合结果而不依赖包 ``__init__``，
从而消除 ``protocol`` ↔ ``parsing`` 的循环导入（不再需要 ``noqa``）。
消息顺序与拆分前完全一致，``protocol/schema.json`` 字节不变。
"""

from __future__ import annotations

from typing import Annotated, get_args

from pydantic import BaseModel, Field

from protocol.c2s import CLIENT_MESSAGE_MODELS, ClientMessageUnion
from protocol.common import ClientToServerMessage, Direction
from protocol.s2c import SERVER_MESSAGE_MODELS, ServerMessageUnion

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
