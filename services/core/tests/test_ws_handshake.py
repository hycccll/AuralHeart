"""WS 握手与分发错误测试：session.open 校验、未知/未实现消息、非法 payload、
traceId、内部异常脱敏、重复 open 幂等。

运行（在 services/core 下）::

    uv run pytest -q tests/test_ws_handshake.py
"""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient
from pydantic import BaseModel

from session.registry import MessageContext
from tests.support_ws import (
    drain_chat,
    expect_error,
    make_app,
    open_session,
    plain_app,
    start_chat,
)


def test_session_open_rejects_blank_character_id() -> None:
    app = plain_app()
    with TestClient(app) as client, client.websocket_connect("/ws") as ws:
        ws.send_json(
            {
                "type": "session.open",
                "payload": {"characterId": "   ", "contextWindowTokens": 32768},
                "traceId": "trace-blank-char",
            }
        )
        payload = expect_error(ws, "trace-blank-char", "protocol_error")

    assert "characterId" in payload["message"]


def test_session_open_rejects_out_of_range_context_window() -> None:
    app = plain_app()
    with TestClient(app) as client, client.websocket_connect("/ws") as ws:
        ws.send_json(
            {
                "type": "session.open",
                "payload": {"characterId": "char-001", "contextWindowTokens": 512},
                "traceId": "trace-tokens",
            }
        )
        payload = expect_error(ws, "trace-tokens", "protocol_error")

    assert "contextWindowTokens" in payload["message"]


def test_repeated_session_open_same_character_is_idempotent(tmp_path: Path) -> None:
    app = make_app(tmp_path)
    with TestClient(app) as client, client.websocket_connect("/ws") as ws:
        open_session(ws, trace_id="trace-open-1")
        open_session(ws, trace_id="trace-open-2")
        start_chat(ws, "再来一次", trace_id="trace-after-repeat")
        deltas, _done = drain_chat(ws, "trace-after-repeat")

    assert "".join(delta["text"] for delta in deltas) == "再来一次"


def test_unknown_message_type_returns_unknown_message() -> None:
    app = plain_app()
    with TestClient(app) as client, client.websocket_connect("/ws") as ws:
        ws.send_json({"type": "chat.unknown", "payload": {}, "traceId": "trace-unknown"})
        payload = expect_error(ws, "trace-unknown", "unknown_message")

    assert "chat.unknown" in payload["message"]


def test_invalid_payload_returns_protocol_error() -> None:
    app = plain_app()
    with TestClient(app) as client, client.websocket_connect("/ws") as ws:
        open_session(ws)
        ws.send_json({"type": "chat.send", "payload": {}, "traceId": "trace-bad-payload"})
        payload = expect_error(ws, "trace-bad-payload", "protocol_error")

    assert "text" in payload["message"]


def test_business_message_before_handshake_is_rejected() -> None:
    app = plain_app()
    with TestClient(app) as client, client.websocket_connect("/ws") as ws:
        start_chat(ws, "还没握手", trace_id="trace-no-handshake")
        payload = expect_error(ws, "trace-no-handshake", "protocol_error")

    assert "session.open" in payload["message"]


def test_unimplemented_protocol_message_returns_unknown_message() -> None:
    app = plain_app()
    with TestClient(app) as client, client.websocket_connect("/ws") as ws:
        open_session(ws)
        ws.send_json({"type": "memory.list", "payload": {}, "traceId": "trace-memory"})
        payload = expect_error(ws, "trace-memory", "unknown_message")

    assert "尚未实现" in payload["message"]


def test_internal_exception_is_masked() -> None:
    app = plain_app()

    async def explode(_ctx: MessageContext, _message: BaseModel) -> None:
        raise RuntimeError("SECRET-marker /internal/path.py")

    app.state.handler_registry.register("action.done", explode)

    with TestClient(app) as client, client.websocket_connect("/ws") as ws:
        open_session(ws)
        ws.send_json(
            {"type": "action.done", "payload": {"actionId": "act-1"}, "traceId": "trace-boom"}
        )
        payload = expect_error(ws, "trace-boom", "internal_error")

    assert "SECRET-marker" not in payload["message"]
    assert "Traceback" not in payload["message"]
    assert "/internal/path.py" not in payload["message"]
