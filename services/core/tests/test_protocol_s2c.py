"""协议 S→C 消息测试：载荷字段（含 feeling/emotion）、样例往返、error 错误码。

运行（在 services/core 下）::

    uv run pytest -q tests/test_protocol_s2c.py
"""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping
from typing import Any

import pytest

from protocol import (
    MODEL_BY_TYPE,
    SERVER_MESSAGE_TYPES,
    Direction,
    ErrorCode,
    ErrorMessage,
    Message,
    ProtocolError,
    dump_message,
    message_to_dict,
    parse_message,
    parse_server_message,
)
from tests.support_protocol import REQUIRED_ERROR_CODES, SERVER_PAYLOAD_KEYS, SERVER_SAMPLES


@pytest.mark.parametrize("msg_type", sorted(SERVER_PAYLOAD_KEYS))
def test_server_payload_field_names(msg_type: str) -> None:
    """§8 写明载荷键的 S→C 消息：逐字段核对，含 feeling/emotion 载荷结构。"""
    payload_model = MODEL_BY_TYPE[msg_type].model_fields["payload"].annotation
    assert payload_model is not None
    assert set(payload_model.model_fields) == SERVER_PAYLOAD_KEYS[msg_type]


@pytest.mark.parametrize("msg_type", SERVER_MESSAGE_TYPES)
def test_server_messages_roundtrip(msg_type: str) -> None:
    sample = SERVER_SAMPLES[msg_type]
    parser: Callable[[str | bytes | Mapping[str, Any]], Message] = parse_server_message

    message = parser(sample)
    assert message.type == msg_type
    assert message.direction is Direction.SERVER_TO_CLIENT

    wire_text = dump_message(message)
    assert isinstance(wire_text, str)
    encoded = json.loads(wire_text)
    assert encoded["type"] == msg_type
    assert encoded["payload"] == sample["payload"]
    assert message_to_dict(message) == encoded

    assert parse_message(wire_text) == message
    assert parse_message(message_to_dict(message)) == message
    assert parser(encoded) == message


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
