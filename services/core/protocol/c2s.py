"""C→S 消息族（设计 v1 §8）：session.open / chat.send / chat.cancel /
action.done / memory.list|delete|export / settings.get|patch。

§8 只写了用途、没写载荷键的消息（``memory.*`` / ``settings.patch``）用
``additionalProperties`` 透传，不臆造业务字段；字段定稿后再收紧。
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import ConfigDict, Field

from protocol.common import ClientToServerMessage, ProtocolModel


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

#: 按 type 判别的 C→S 信封联合，供 WS 服务端只接受客户端消息时使用。
#: Python 的静态联合无法由运行时元组展开得到，故显式列出全部模型；
#: ``protocol.__init__`` 的 ``_assert_union_matches`` 在导入时校验两者不漂移。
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
