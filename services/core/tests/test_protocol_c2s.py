"""协议 C→S 消息测试：载荷字段清单、样例解析/往返、客户端侧校验错误。

运行（在 services/core 下）::

    uv run pytest -q tests/test_protocol_c2s.py
"""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping
from typing import Any

import pytest

from protocol import (
    CLIENT_MESSAGE_TYPES,
    MODEL_BY_TYPE,
    Direction,
    ErrorCode,
    Message,
    ProtocolError,
    dump_message,
    message_to_dict,
    parse_client_message,
    parse_message,
    parse_server_message,
)
from tests.support_protocol import CLIENT_PAYLOAD_KEYS, CLIENT_SAMPLES


@pytest.mark.parametrize("msg_type", sorted(CLIENT_PAYLOAD_KEYS))
def test_client_payload_field_names(msg_type: str) -> None:
    """§8 写明载荷键的 C→S 消息：逐字段核对，防止自创/漏写业务字段。"""
    payload_model = MODEL_BY_TYPE[msg_type].model_fields["payload"].annotation
    assert payload_model is not None
    assert set(payload_model.model_fields) == CLIENT_PAYLOAD_KEYS[msg_type]


@pytest.mark.parametrize("msg_type", CLIENT_MESSAGE_TYPES)
def test_client_messages_roundtrip(msg_type: str) -> None:
    sample = CLIENT_SAMPLES[msg_type]
    parser: Callable[[str | bytes | Mapping[str, Any]], Message] = parse_client_message

    message = parser(sample)
    assert message.type == msg_type
    assert message.direction is Direction.CLIENT_TO_SERVER

    wire_text = dump_message(message)
    assert isinstance(wire_text, str)
    encoded = json.loads(wire_text)
    assert encoded["type"] == msg_type
    assert encoded["payload"] == sample["payload"]
    assert message_to_dict(message) == encoded

    assert parse_message(wire_text) == message
    assert parse_message(message_to_dict(message)) == message
    assert parser(encoded) == message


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


def test_client_message_wrong_direction_is_rejected() -> None:
    with pytest.raises(ProtocolError) as exc_info:
        parse_server_message({"type": "chat.send", "payload": {"text": "hi"}})

    assert exc_info.value.code is ErrorCode.PROTOCOL_ERROR
    assert "方向错误" in exc_info.value.message
    assert "c2s" in exc_info.value.message
