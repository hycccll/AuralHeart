"""聆心通信协议 v1（P0）的 pydantic v2 消息模型。

消息清单唯一来源：`docs/聆心-设计-v1.md` §8「通信协议」。
信封固定为 ``{"type": <消息名>, "payload": {...}}``：

- ``type`` 是判别字段（pydantic discriminated union）；
- ``payload`` 的键名与 §8 载荷键一一对应，统一 camelCase；
- C→S 与 S→C 分别建模，另提供合并后的 ``Message`` 用于按 type 自动分发。

§8 只写了用途、没有写载荷键的消息（``memory.list`` 等）使用允许额外字段的
payload 模型透传任意 JSON 对象，不臆造业务字段；待对应任务定稿后再收紧，见
``docs/协议消息说明.md`` 的「未定义/待定」一节。
"""

from __future__ import annotations

from enum import StrEnum
from typing import Annotated, Any, ClassVar, Literal, get_args

from pydantic import BaseModel, ConfigDict, Field


class Direction(StrEnum):
    """消息方向（仅用于分组/校验，不进入线上信封）。"""

    CLIENT_TO_SERVER = "c2s"
    SERVER_TO_CLIENT = "s2c"


class ProtocolModel(BaseModel):
    """协议模型基类：默认拒绝 §8 未定义的字段，尽早暴露拼写/版本不一致。"""

    model_config = ConfigDict(extra="forbid")


# ---------------------------------------------------------------------------
# 错误码（error 消息）
# ---------------------------------------------------------------------------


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


# ---------------------------------------------------------------------------
# C→S 载荷
# ---------------------------------------------------------------------------


class SessionOpenPayload(ProtocolModel):
    """`session.open` 载荷。"""

    characterId: str = Field(min_length=1, description="角色 ID；P0 单角色")
    contextWindowTokens: int = Field(
        gt=0, description="上下文窗口 token 预算（如 8192/32768/131072）"
    )


class ChatSendPayload(ProtocolModel):
    """`chat.send` 载荷。"""

    text: str = Field(description="用户输入文本")
    attachments: list[dict[str, Any]] | None = Field(
        default=None,
        description="§8 只给出 attachments?，元素结构未定义；P0 文字对话不使用，保留透传",
    )


class ChatCancelPayload(ProtocolModel):
    """`chat.cancel` 载荷。"""

    turnId: str = Field(min_length=1, description="要取消的回合 ID")


class ActionDonePayload(ProtocolModel):
    """`action.done` 载荷。"""

    actionId: str = Field(min_length=1, description="前端已播放/结束的动作 ID")


class MemoryListPayload(ProtocolModel):
    """`memory.list` 载荷（§8 仅写「管理页」，键未定义，P0 透传）。"""

    model_config = ConfigDict(extra="allow")


class MemoryDeletePayload(ProtocolModel):
    """`memory.delete` 载荷（§8 仅写「管理页」，键未定义，P0 透传）。"""

    model_config = ConfigDict(extra="allow")


class MemoryExportPayload(ProtocolModel):
    """`memory.export` 载荷（§8 仅写「管理页」，键未定义，P0 透传）。"""

    model_config = ConfigDict(extra="allow")


class SettingsGetPayload(ProtocolModel):
    """`settings.get` 载荷：§8 未列出参数，P0 为空对象。"""


class SettingsPatchPayload(ProtocolModel):
    """`settings.patch` 载荷（§8 仅写「配置」，键未定义，P0 透传）。"""

    model_config = ConfigDict(extra="allow")


# ---------------------------------------------------------------------------
# S→C 载荷
# ---------------------------------------------------------------------------


class ChatDeltaPayload(ProtocolModel):
    """`chat.delta` 载荷。"""

    turnId: str = Field(min_length=1, description="回合 ID")
    text: str = Field(description="本轮增量文本")


class ChatDonePayload(ProtocolModel):
    """`chat.done` 载荷。"""

    turnId: str = Field(min_length=1, description="回合 ID")
    messageId: str = Field(min_length=1, description="本轮助手消息 ID（messages 表主键）")
    toolCalls: list[dict[str, Any]] = Field(
        description="本轮工具调用摘要；元素结构 §8 未定义，P0 可为空数组"
    )
    finishReason: str | None = Field(
        default=None,
        description=(
            "模型结束原因（stop/length/tool_calls 等，原样透传上游 finish_reason）；"
            "§8 未定义，T2-6 追加的可选字段，未知时省略"
        ),
    )


class ToolStatusPayload(ProtocolModel):
    """`tool.status` 载荷。"""

    turnId: str = Field(min_length=1, description="回合 ID")
    tool: str = Field(min_length=1, description="工具名，如 memory.search")
    state: str = Field(
        min_length=1,
        description="工具状态；§8 未定义取值集合，示例 running/succeeded/failed，待 T2-2 定稿",
    )


class Feeling(ProtocolModel):
    """模型自评的四分量 + emotion（设计 v1 §6.1/§7.1）。"""

    emotion: str = Field(min_length=1, description="情绪标签")
    trust: float = Field(ge=0, le=1)
    attachment: float = Field(ge=0, le=1)
    security: float = Field(ge=0, le=1)
    connection: float = Field(ge=0, le=1)


class EmotionState(ProtocolModel):
    """当前情绪状态；字段取自设计 v1 §9 的 emotion_state 列（协议用 camelCase）。"""

    valence: float
    arousal: float
    energy: float
    closeness: float
    moodLabel: str


class EmotionUpdatePayload(ProtocolModel):
    """`emotion.update` 载荷。"""

    state: EmotionState
    feeling: Feeling


class MemoryDebugPayload(ProtocolModel):
    """`memory.debug` 载荷。"""

    injectedIds: list[str] = Field(description="本轮实际注入上下文的记忆 ID")
    suppressedIds: list[str] = Field(description="本轮被压制、未注入的记忆 ID")
    budget: dict[str, Any] = Field(
        description="预算/裁剪信息；§8 未定义内部键，结构由 T7-3a 调试接口定稿"
    )


class WorldSnapshotPayload(ProtocolModel):
    """`world.snapshot` 载荷（§8 仅写「表现层用」，键未定义，P0 透传）。"""

    model_config = ConfigDict(extra="allow")


class ActionStartPayload(ProtocolModel):
    """`action.start` 载荷。

    §8 未列动作细节；仅以 §8 ``action.done {actionId}`` 反推配对键 ``actionId``。
    动作种类/参数暂按允许额外字段透传，待 T6-3/T6-4 定稿。
    """

    model_config = ConfigDict(extra="allow")

    actionId: str = Field(min_length=1, description="动作 ID，前端播放后以 action.done 回执")


class ErrorPayload(ProtocolModel):
    """`error` 载荷。"""

    code: ErrorCode
    message: str = Field(description="可读错误信息")
    retryable: bool = Field(description="调用方是否可安全重试")


# ---------------------------------------------------------------------------
# 消息信封
# ---------------------------------------------------------------------------


class ClientToServerMessage(ProtocolModel):
    """C→S 消息基类（direction 仅类属性，不序列化）。"""

    direction: ClassVar[Direction] = Direction.CLIENT_TO_SERVER


class ServerToClientMessage(ProtocolModel):
    """S→C 消息基类（direction 仅类属性，不序列化）。"""

    direction: ClassVar[Direction] = Direction.SERVER_TO_CLIENT


class SessionOpen(ClientToServerMessage):
    type: Literal["session.open"]
    payload: SessionOpenPayload


class ChatSend(ClientToServerMessage):
    type: Literal["chat.send"]
    payload: ChatSendPayload


class ChatCancel(ClientToServerMessage):
    type: Literal["chat.cancel"]
    payload: ChatCancelPayload


class ActionDone(ClientToServerMessage):
    type: Literal["action.done"]
    payload: ActionDonePayload


class MemoryList(ClientToServerMessage):
    type: Literal["memory.list"]
    payload: MemoryListPayload


class MemoryDelete(ClientToServerMessage):
    type: Literal["memory.delete"]
    payload: MemoryDeletePayload


class MemoryExport(ClientToServerMessage):
    type: Literal["memory.export"]
    payload: MemoryExportPayload


class SettingsGet(ClientToServerMessage):
    type: Literal["settings.get"]
    payload: SettingsGetPayload


class SettingsPatch(ClientToServerMessage):
    type: Literal["settings.patch"]
    payload: SettingsPatchPayload


class ChatDelta(ServerToClientMessage):
    type: Literal["chat.delta"]
    payload: ChatDeltaPayload


class ChatDone(ServerToClientMessage):
    type: Literal["chat.done"]
    payload: ChatDonePayload


class ToolStatus(ServerToClientMessage):
    type: Literal["tool.status"]
    payload: ToolStatusPayload


class EmotionUpdate(ServerToClientMessage):
    type: Literal["emotion.update"]
    payload: EmotionUpdatePayload


class MemoryDebug(ServerToClientMessage):
    type: Literal["memory.debug"]
    payload: MemoryDebugPayload


class WorldSnapshot(ServerToClientMessage):
    type: Literal["world.snapshot"]
    payload: WorldSnapshotPayload


class ActionStart(ServerToClientMessage):
    type: Literal["action.start"]
    payload: ActionStartPayload


class ErrorMessage(ServerToClientMessage):
    type: Literal["error"]
    payload: ErrorPayload


# ---------------------------------------------------------------------------
# 方向分组与合并判别联合
# ---------------------------------------------------------------------------

CLIENT_MESSAGE_MODELS: tuple[type[ClientToServerMessage], ...] = (
    SessionOpen,
    ChatSend,
    ChatCancel,
    ActionDone,
    MemoryList,
    MemoryDelete,
    MemoryExport,
    SettingsGet,
    SettingsPatch,
)

SERVER_MESSAGE_MODELS: tuple[type[ServerToClientMessage], ...] = (
    ChatDelta,
    ChatDone,
    ToolStatus,
    EmotionUpdate,
    MemoryDebug,
    WorldSnapshot,
    ActionStart,
    ErrorMessage,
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
# Python 的静态联合无法由运行时元组展开得到，故显式列出全部模型；
# 下方 _assert_union_matches 在导入时校验它与模型清单不漂移。
ClientMessageUnion = (
    SessionOpen
    | ChatSend
    | ChatCancel
    | ActionDone
    | MemoryList
    | MemoryDelete
    | MemoryExport
    | SettingsGet
    | SettingsPatch
)
ClientMessage = Annotated[
    ClientMessageUnion,
    Field(discriminator="type"),
]

#: 按 type 判别的 S→C 信封联合，供前端/测试只接受服务端消息时使用。
ServerMessageUnion = (
    ChatDelta
    | ChatDone
    | ToolStatus
    | EmotionUpdate
    | MemoryDebug
    | WorldSnapshot
    | ActionStart
    | ErrorMessage
)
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
