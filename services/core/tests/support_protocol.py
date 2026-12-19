"""协议测试共享样例与期望值（T-S2 从 test_protocol.py 拆出）。

本文件不是测试模块；只提供 §8 各消息样例、期望清单与载荷键集合，供
``test_protocol_c2s.py`` / ``test_protocol_s2c.py`` / ``test_protocol_contract.py``
共用，避免三份重复数据。
"""

from __future__ import annotations

from typing import Any

# ---------------------------------------------------------------------------
# §8 的 17 条消息样例
# ---------------------------------------------------------------------------

CLIENT_SAMPLES: dict[str, dict[str, Any]] = {
    "session.open": {
        "type": "session.open",
        "payload": {"characterId": "char-001", "contextWindowTokens": 32768},
    },
    "chat.send": {
        "type": "chat.send",
        "payload": {"text": "今天有点累，陪我说说话。"},
    },
    "chat.cancel": {
        "type": "chat.cancel",
        "payload": {"turnId": "turn-001"},
    },
    "action.done": {
        "type": "action.done",
        "payload": {"actionId": "act-001"},
    },
    # 以下 5 条 §8 只写了用途，未定义载荷键，P0 用空对象示例。
    "memory.list": {"type": "memory.list", "payload": {}},
    "memory.delete": {"type": "memory.delete", "payload": {}},
    "memory.export": {"type": "memory.export", "payload": {}},
    "settings.get": {"type": "settings.get", "payload": {}},
    "settings.patch": {"type": "settings.patch", "payload": {}},
}

SERVER_SAMPLES: dict[str, dict[str, Any]] = {
    "chat.accepted": {
        "type": "chat.accepted",
        "payload": {
            "turnId": "turn-001",
            "userMessageIds": ["umsg-001", "umsg-002"],
            "kind": "reply",
        },
    },
    "chat.delta": {
        "type": "chat.delta",
        "payload": {"turnId": "turn-001", "messageId": "msg-001", "index": 0, "text": "我在。"},
    },
    "chat.done": {
        "type": "chat.done",
        "payload": {
            "turnId": "turn-001",
            "messageId": "msg-001",
            "messageIds": ["msg-001"],
            "toolCalls": [],
        },
    },
    "tool.status": {
        "type": "tool.status",
        "payload": {"turnId": "turn-001", "tool": "memory.search", "state": "running"},
    },
    "emotion.update": {
        "type": "emotion.update",
        "payload": {
            "state": {
                "valence": 0.2,
                "arousal": 0.4,
                "energy": 0.6,
                "closeness": 0.7,
                "moodLabel": "平静",
            },
            "feeling": {
                "emotion": "calm",
                "trust": 0.7,
                "attachment": 0.5,
                "security": 0.6,
                "connection": 0.5,
            },
        },
    },
    "memory.debug": {
        "type": "memory.debug",
        "payload": {"injectedIds": [], "suppressedIds": [], "budget": {}},
    },
    # §8 只写「表现层用」，未定义载荷键。
    "world.snapshot": {"type": "world.snapshot", "payload": {}},
    "action.start": {
        "type": "action.start",
        "payload": {"actionId": "act-001"},
    },
    "error": {
        "type": "error",
        "payload": {"code": "model_unavailable", "message": "模型暂时不可用", "retryable": True},
    },
}

SAMPLES: dict[str, dict[str, Any]] = {**CLIENT_SAMPLES, **SERVER_SAMPLES}

EXPECTED_CLIENT_MESSAGE_TYPES = (
    "session.open",
    "chat.send",
    "chat.cancel",
    "action.done",
    "memory.list",
    "memory.delete",
    "memory.export",
    "settings.get",
    "settings.patch",
)

EXPECTED_SERVER_MESSAGE_TYPES = (
    "chat.accepted",
    "chat.delta",
    "chat.done",
    "tool.status",
    "emotion.update",
    "memory.debug",
    "world.snapshot",
    "action.start",
    "error",
)

# §8 里写明了载荷键的消息；逐字段核对，防止自创/漏写业务字段。
EXPECTED_PAYLOAD_KEYS: dict[str, set[str]] = {
    "session.open": {"characterId", "contextWindowTokens"},
    "chat.send": {"text", "attachments"},
    "chat.cancel": {"turnId"},
    "action.done": {"actionId"},
    "settings.get": set(),
    "chat.accepted": {"turnId", "userMessageIds", "kind"},
    "chat.delta": {"turnId", "messageId", "index", "text"},
    "chat.done": {"turnId", "messageId", "messageIds", "toolCalls", "finishReason"},
    "tool.status": {"turnId", "tool", "state"},
    "emotion.update": {"state", "feeling"},
    "memory.debug": {"injectedIds", "suppressedIds", "budget"},
    "action.start": {"actionId"},
    "error": {"code", "message", "retryable"},
}

CLIENT_PAYLOAD_KEYS: dict[str, set[str]] = {
    msg_type: keys for msg_type, keys in EXPECTED_PAYLOAD_KEYS.items() if msg_type in CLIENT_SAMPLES
}
SERVER_PAYLOAD_KEYS: dict[str, set[str]] = {
    msg_type: keys for msg_type, keys in EXPECTED_PAYLOAD_KEYS.items() if msg_type in SERVER_SAMPLES
}

# §8 未定义载荷键、允许透传的消息。
OPAQUE_PAYLOAD_MESSAGES = {
    "memory.list",
    "memory.delete",
    "memory.export",
    "settings.patch",
    "world.snapshot",
}

REQUIRED_ERROR_CODES = {
    "protocol_error",
    "unknown_message",
    "model_unavailable",
    "tool_timeout",
    "cancelled",
    "internal_error",
}
