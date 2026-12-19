"""聆心通信协议（P0）：pydantic v2 消息模型、解析入口与 schema 生成器。

T-S1 按消息族拆分（文件见 ``protocol.common`` / ``protocol.c2s`` /
``protocol.s2c``，注册表见 ``protocol.registry``），本模块只做对外导出：

- 各条消息模型与共享类型（``Direction`` / ``ErrorCode`` / ``ProtocolModel``）原样
  re-export，调用方 import 不变；
- 消息清单、type ↔ model 映射、方向元数据与判别联合（``ClientMessage`` /
  ``ServerMessage`` / ``Message``）由 ``protocol.registry`` 汇总，本模块转出；
- ``protocol/schema.json`` 由 ``protocol.generate`` 从 ``Message`` 生成。

§8 只写了用途、没有写载荷键的消息（``memory.list`` 等）使用允许额外字段的
payload 模型透传任意 JSON 对象，不臆造业务字段；待对应任务定稿后再收紧，见
``docs/协议消息说明.md`` 的「未定义/待定」一节。
"""

from __future__ import annotations

from protocol.c2s import (
    ActionDone,
    ActionDonePayload,
    ChatCancel,
    ChatCancelPayload,
    ChatSend,
    ChatSendPayload,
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
from protocol.parsing import (
    ProtocolError,
    dump_message,
    message_to_dict,
    parse_client_message,
    parse_message,
    parse_server_message,
)
from protocol.registry import (
    ALL_MESSAGE_TYPES,
    CLIENT_MESSAGE_MODELS,
    CLIENT_MESSAGE_TYPES,
    MESSAGE_DIRECTIONS,
    MESSAGE_MODELS,
    MESSAGE_TYPES_BY_MODEL,
    MODEL_BY_TYPE,
    SERVER_MESSAGE_MODELS,
    SERVER_MESSAGE_TYPES,
    ClientMessage,
    Message,
    ServerMessage,
)
from protocol.s2c import (
    ActionStart,
    ActionStartPayload,
    ChatAccepted,
    ChatAcceptedPayload,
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
    ToolStatus,
    ToolStatusPayload,
    WorldSnapshot,
    WorldSnapshotPayload,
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
    "ChatAccepted",
    "ChatAcceptedPayload",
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
