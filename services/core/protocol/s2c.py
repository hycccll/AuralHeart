"""S→C 消息族（设计 v1 §8）：chat.delta / chat.done / tool.status /
emotion.update / memory.debug / world.snapshot / action.start / error。

``Feeling`` / ``EmotionState`` 只被 ``emotion.update`` 使用，放在本族内。
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import ConfigDict, Field

from protocol.common import ErrorCode, ProtocolModel, ServerToClientMessage


class ChatDeltaPayload(ProtocolModel):
    """`chat.delta` 载荷。"""

    turnId: str = Field(min_length=1, description="回合 ID")
    messageId: str = Field(min_length=1, description="本条助手气泡的消息 ID（本轮内唯一）")
    index: int = Field(ge=0, description="本条气泡在本轮内的序号（从 0 起）")
    text: str = Field(description="本轮增量文本")


class ChatAcceptedPayload(ProtocolModel):
    """`chat.accepted` 载荷：服务端已把一批用户消息组成一个回合。"""

    turnId: str = Field(min_length=1, description="回合 ID；本回合后续 delta/done 都带它")
    userMessageIds: list[str] = Field(
        description="本批用户消息在 messages 表中的 ID，按用户发送顺序"
    )
    kind: Literal["reply", "proactive"] = Field(
        default="reply", description="reply=响应用户消息；proactive=角色主动发起"
    )


class ChatDonePayload(ProtocolModel):
    """`chat.done` 载荷。"""

    turnId: str = Field(min_length=1, description="回合 ID")
    messageId: str = Field(min_length=1, description="本轮最后一条助手消息 ID（兼容字段）")
    messageIds: list[str] = Field(
        description="本轮生成的全部助手消息 ID，按气泡顺序；空回复时为空列表"
    )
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


class ChatDelta(ServerToClientMessage):
    type: Literal["chat.delta"]
    payload: ChatDeltaPayload


class ChatAccepted(ServerToClientMessage):
    type: Literal["chat.accepted"]
    payload: ChatAcceptedPayload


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


SERVER_MESSAGE_MODELS: tuple[type[ServerToClientMessage], ...] = (
    ChatAccepted,
    ChatDelta,
    ChatDone,
    ToolStatus,
    EmotionUpdate,
    MemoryDebug,
    WorldSnapshot,
    ActionStart,
    ErrorMessage,
)

#: 按 type 判别的 S→C 信封联合，供前端/测试只接受服务端消息时使用。
#: 静态联合与运行时清单由 ``protocol.__init__`` 导入时校验一致。
ServerMessageUnion = (
    ChatAccepted
    | ChatDelta
    | ChatDone
    | ToolStatus
    | EmotionUpdate
    | MemoryDebug
    | WorldSnapshot
    | ActionStart
    | ErrorMessage
)
