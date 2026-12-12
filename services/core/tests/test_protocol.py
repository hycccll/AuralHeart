"""协议契约测试：§8 每条消息的样例、错误路径与 schema.json 一致性。

运行（在 services/core 下）::

    uv run pytest -q tests/test_protocol.py
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable, Iterator, Mapping
from typing import Any

import pytest

from protocol import (
    ALL_MESSAGE_TYPES,
    CLIENT_MESSAGE_TYPES,
    MESSAGE_DIRECTIONS,
    MODEL_BY_TYPE,
    SERVER_MESSAGE_TYPES,
    Direction,
    ErrorCode,
    ErrorMessage,
    Message,
    ProtocolError,
    dump_message,
    message_to_dict,
    parse_client_message,
    parse_message,
    parse_server_message,
)
from protocol.generate import DEFAULT_OUTPUT, check_schema, render_schema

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
    "chat.delta": {
        "type": "chat.delta",
        "payload": {"turnId": "turn-001", "text": "我在。"},
    },
    "chat.done": {
        "type": "chat.done",
        "payload": {"turnId": "turn-001", "messageId": "msg-001", "toolCalls": []},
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
    "chat.delta": {"turnId", "text"},
    "chat.done": {"turnId", "messageId", "toolCalls", "finishReason"},
    "tool.status": {"turnId", "tool", "state"},
    "emotion.update": {"state", "feeling"},
    "memory.debug": {"injectedIds", "suppressedIds", "budget"},
    "action.start": {"actionId"},
    "error": {"code", "message", "retryable"},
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


# ---------------------------------------------------------------------------
# 消息清单 / 模型结构
# ---------------------------------------------------------------------------


def test_message_catalog_matches_design_section_8() -> None:
    assert CLIENT_MESSAGE_TYPES == EXPECTED_CLIENT_MESSAGE_TYPES
    assert SERVER_MESSAGE_TYPES == EXPECTED_SERVER_MESSAGE_TYPES
    assert len(ALL_MESSAGE_TYPES) == 17
    assert len(set(ALL_MESSAGE_TYPES)) == 17
    assert set(SAMPLES) == set(ALL_MESSAGE_TYPES)
    assert set(MODEL_BY_TYPE) == set(ALL_MESSAGE_TYPES)


@pytest.mark.parametrize("msg_type", sorted(EXPECTED_PAYLOAD_KEYS))
def test_payload_field_names_match_design_section_8(msg_type: str) -> None:
    payload_model = MODEL_BY_TYPE[msg_type].model_fields["payload"].annotation
    assert payload_model is not None
    assert set(payload_model.model_fields) == EXPECTED_PAYLOAD_KEYS[msg_type]


@pytest.mark.parametrize("msg_type", sorted(OPAQUE_PAYLOAD_MESSAGES))
def test_undefined_payloads_stay_opaque(msg_type: str) -> None:
    payload_model = MODEL_BY_TYPE[msg_type].model_fields["payload"].annotation
    assert payload_model is not None
    assert payload_model.model_fields == {}
    assert payload_model.model_config.get("extra") == "allow"


def test_message_direction_metadata() -> None:
    assert MESSAGE_DIRECTIONS["session.open"] is Direction.CLIENT_TO_SERVER
    assert MESSAGE_DIRECTIONS["error"] is Direction.SERVER_TO_CLIENT
    assert set(MESSAGE_DIRECTIONS) == set(ALL_MESSAGE_TYPES)


# ---------------------------------------------------------------------------
# 合法样例：序列化 / 反序列化
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("msg_type", ALL_MESSAGE_TYPES)
def test_every_message_roundtrips(msg_type: str) -> None:
    sample = SAMPLES[msg_type]
    is_client = msg_type in CLIENT_MESSAGE_TYPES
    parser: Callable[[str | bytes | Mapping[str, Any]], Message] = (
        parse_client_message if is_client else parse_server_message
    )

    message = parser(sample)
    assert message.type == msg_type
    expected_direction = Direction.CLIENT_TO_SERVER if is_client else Direction.SERVER_TO_CLIENT
    assert message.direction is expected_direction

    wire_text = dump_message(message)
    assert isinstance(wire_text, str)
    encoded = json.loads(wire_text)
    assert encoded["type"] == msg_type
    assert encoded["payload"] == sample["payload"]
    assert message_to_dict(message) == encoded

    assert parse_message(wire_text) == message
    assert parse_message(message_to_dict(message)) == message
    assert parser(encoded) == message


# ---------------------------------------------------------------------------
# 错误路径：可读错误
# ---------------------------------------------------------------------------


def test_unknown_message_type_is_readable() -> None:
    with pytest.raises(ProtocolError) as exc_info:
        parse_message({"type": "chat.unknown", "payload": {}})

    error = exc_info.value
    assert error.code is ErrorCode.UNKNOWN_MESSAGE
    assert "未知消息类型" in error.message
    assert "chat.unknown" in error.message
    assert "chat.send" in error.message


def test_missing_type_is_readable() -> None:
    with pytest.raises(ProtocolError) as exc_info:
        parse_message({"payload": {}})

    assert exc_info.value.code is ErrorCode.PROTOCOL_ERROR
    assert "缺少必填字段 type" in exc_info.value.message


def test_empty_or_non_string_type_is_readable() -> None:
    for raw in ({"type": "", "payload": {}}, {"type": 123, "payload": {}}):
        with pytest.raises(ProtocolError) as exc_info:
            parse_message(raw)
        assert exc_info.value.code is ErrorCode.PROTOCOL_ERROR
        assert "type" in exc_info.value.message


def test_missing_payload_is_readable() -> None:
    with pytest.raises(ProtocolError) as exc_info:
        parse_message({"type": "chat.send"})

    assert exc_info.value.code is ErrorCode.PROTOCOL_ERROR
    assert "chat.send.payload" in exc_info.value.message
    assert "缺少必填字段" in exc_info.value.message


def test_missing_payload_field_is_readable() -> None:
    with pytest.raises(ProtocolError) as exc_info:
        parse_client_message({"type": "session.open", "payload": {"characterId": "char-001"}})

    assert exc_info.value.code is ErrorCode.PROTOCOL_ERROR
    assert "contextWindowTokens" in exc_info.value.message
    assert "缺少必填字段" in exc_info.value.message


def test_extra_payload_field_is_rejected_readably() -> None:
    with pytest.raises(ProtocolError) as exc_info:
        parse_client_message({"type": "chat.send", "payload": {"text": "hi", "inventedField": 1}})

    assert exc_info.value.code is ErrorCode.PROTOCOL_ERROR
    assert "inventedField" in exc_info.value.message
    assert "不允许的字段" in exc_info.value.message


def test_wrong_direction_is_rejected() -> None:
    with pytest.raises(ProtocolError) as exc_info:
        parse_server_message({"type": "chat.send", "payload": {"text": "hi"}})

    assert exc_info.value.code is ErrorCode.PROTOCOL_ERROR
    assert "方向错误" in exc_info.value.message
    assert "c2s" in exc_info.value.message


def test_invalid_json_is_readable() -> None:
    with pytest.raises(ProtocolError) as exc_info:
        parse_message("{not-json")

    assert exc_info.value.code is ErrorCode.PROTOCOL_ERROR
    assert "JSON 解析失败" in exc_info.value.message


def test_non_object_json_is_readable() -> None:
    for raw in ("[]", "123", "null"):
        with pytest.raises(ProtocolError) as exc_info:
            parse_message(raw)
        assert exc_info.value.code is ErrorCode.PROTOCOL_ERROR
        assert "JSON 对象" in exc_info.value.message


def test_protocol_error_can_become_error_payload() -> None:
    error = ProtocolError("坏消息", code=ErrorCode.UNKNOWN_MESSAGE)
    assert error.as_error_payload(retryable=True) == {
        "code": "unknown_message",
        "message": "坏消息",
        "retryable": True,
    }


# ---------------------------------------------------------------------------
# error 错误码
# ---------------------------------------------------------------------------


def test_error_code_enum_covers_required_scenarios() -> None:
    assert {code.value for code in ErrorCode} >= REQUIRED_ERROR_CODES


@pytest.mark.parametrize("code", sorted(REQUIRED_ERROR_CODES))
def test_error_message_accepts_each_required_code(code: str) -> None:
    message = parse_server_message(
        {
            "type": "error",
            "payload": {
                "code": code,
                "message": "示例错误",
                "retryable": code in {"model_unavailable", "tool_timeout"},
            },
        }
    )
    assert isinstance(message, ErrorMessage)
    assert message.payload.code is ErrorCode(code)
    assert isinstance(message.payload.retryable, bool)


def test_unknown_error_code_is_rejected() -> None:
    with pytest.raises(ProtocolError) as exc_info:
        parse_server_message(
            {"type": "error", "payload": {"code": "bogus", "message": "x", "retryable": False}}
        )
    assert "code" in exc_info.value.message


# ---------------------------------------------------------------------------
# schema.json：可重复生成、可重新加载、样例可通过校验
# ---------------------------------------------------------------------------


def _load_schema() -> dict[str, Any]:
    return json.loads(DEFAULT_OUTPUT.read_text(encoding="utf-8"))


def _iter_refs(node: Any) -> Iterator[str]:
    if isinstance(node, dict):
        if isinstance(node.get("$ref"), str):
            yield node["$ref"]
        for value in node.values():
            yield from _iter_refs(value)
    elif isinstance(node, list):
        for item in node:
            yield from _iter_refs(item)


def _resolve_ref(schema: dict[str, Any], ref: str) -> dict[str, Any]:
    prefix = "#/$defs/"
    assert ref.startswith(prefix), f"只支持本地 $defs 引用，收到 {ref}"
    name = ref[len(prefix) :]
    assert name in schema["$defs"], f"未定义的 $ref: {ref}"
    return schema["$defs"][name]


def _assert_value_matches(schema: dict[str, Any], subschema: dict[str, Any], value: Any) -> None:
    if "$ref" in subschema:
        _assert_value_matches(schema, _resolve_ref(schema, subschema["$ref"]), value)
        return
    if "anyOf" in subschema or "oneOf" in subschema:
        # 仅 root union 与 attachments 的可空联合使用；分支校验由 pydantic 覆盖。
        return

    expected_type = subschema.get("type")
    if "enum" in subschema:
        assert value in subschema["enum"], f"{value!r} 不在枚举 {subschema['enum']} 中"

    if expected_type == "object":
        assert isinstance(value, dict)
        properties = subschema.get("properties", {})
        for required in subschema.get("required", []):
            assert required in value, f"缺少必填字段 {required}"
        if subschema.get("additionalProperties") is False:
            assert set(value) <= set(properties), f"出现未定义字段: {set(value) - set(properties)}"
        for key, child in value.items():
            if key in properties:
                _assert_value_matches(schema, properties[key], child)
    elif expected_type == "array":
        assert isinstance(value, list)
        items = subschema.get("items")
        if isinstance(items, dict):
            for item in value:
                _assert_value_matches(schema, items, item)
    elif expected_type == "string":
        assert isinstance(value, str)
    elif expected_type == "integer":
        assert isinstance(value, int) and not isinstance(value, bool)
    elif expected_type == "number":
        assert isinstance(value, (int, float)) and not isinstance(value, bool)
    elif expected_type == "boolean":
        assert isinstance(value, bool)
    elif expected_type == "null":
        assert value is None


def test_schema_generation_is_stable_and_committed() -> None:
    first = render_schema()
    second = render_schema()
    assert first == second
    assert (
        hashlib.sha256(first.encode("utf-8")).hexdigest()
        == hashlib.sha256(second.encode("utf-8")).hexdigest()
    )

    with DEFAULT_OUTPUT.open("r", encoding="utf-8", newline="") as handle:
        committed = handle.read()
    # Windows core.autocrlf=true 可能把 checkout 变成 CRLF；内容仍应一致。
    committed = committed.replace("\r\n", "\n").replace("\r", "\n")
    assert committed == first
    assert check_schema() is True


def test_schema_reloads_and_covers_all_messages() -> None:
    schema = _load_schema()
    assert schema["$schema"] == "https://json-schema.org/draft/2020-12/schema"
    assert schema["discriminator"]["propertyName"] == "type"
    assert schema["x-message-types"]["clientToServer"] == list(CLIENT_MESSAGE_TYPES)
    assert schema["x-message-types"]["serverToClient"] == list(SERVER_MESSAGE_TYPES)
    assert schema["x-message-types"]["all"] == list(ALL_MESSAGE_TYPES)

    mapping = schema["discriminator"]["mapping"]
    assert set(mapping) == set(ALL_MESSAGE_TYPES)
    assert len(schema["oneOf"]) == len(ALL_MESSAGE_TYPES)
    assert {item["$ref"] for item in schema["oneOf"]} == set(mapping.values())


def test_schema_has_no_broken_refs() -> None:
    schema = _load_schema()
    for ref in _iter_refs(schema):
        assert ref.startswith("#/$defs/"), f"发现非本地引用: {ref}"
        assert ref[len("#/$defs/") :] in schema["$defs"], f"未定义的 $ref: {ref}"


@pytest.mark.parametrize("msg_type", ALL_MESSAGE_TYPES)
def test_sample_validates_against_schema(msg_type: str) -> None:
    schema = _load_schema()
    sample = SAMPLES[msg_type]
    message_schema = _resolve_ref(schema, schema["discriminator"]["mapping"][msg_type])
    _assert_value_matches(schema, message_schema, sample)
