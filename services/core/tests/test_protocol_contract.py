"""协议契约测试：消息清单/type↔model 映射/方向、通用解析错误、schema.json 一致性。

运行（在 services/core 下）::

    uv run pytest -q tests/test_protocol_contract.py
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterator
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
    ProtocolError,
    parse_message,
)
from protocol.generate import DEFAULT_OUTPUT, check_schema, render_schema
from tests.support_protocol import (
    EXPECTED_CLIENT_MESSAGE_TYPES,
    EXPECTED_SERVER_MESSAGE_TYPES,
    OPAQUE_PAYLOAD_MESSAGES,
    SAMPLES,
)

# ---------------------------------------------------------------------------
# 消息清单 / 模型结构
# ---------------------------------------------------------------------------


def test_message_catalog_matches_design_section_8() -> None:
    assert CLIENT_MESSAGE_TYPES == EXPECTED_CLIENT_MESSAGE_TYPES
    assert SERVER_MESSAGE_TYPES == EXPECTED_SERVER_MESSAGE_TYPES
    assert len(ALL_MESSAGE_TYPES) == 18
    assert len(set(ALL_MESSAGE_TYPES)) == 18
    assert set(SAMPLES) == set(ALL_MESSAGE_TYPES)
    assert set(MODEL_BY_TYPE) == set(ALL_MESSAGE_TYPES)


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
# 通用解析错误：可读错误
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
