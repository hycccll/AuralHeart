"""T1-2 WS 服务端测试：握手、分发、错误码、traceId、流式回显、取消、心跳、重连。

使用 FastAPI TestClient（进程内 ASGI，不占 TCP 端口）；真实起服务的联调实录
见任务报告。运行（在 services/core 下）::

    uv run pytest -q tests/test_ws.py
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from pydantic import BaseModel
from starlette.websockets import WebSocketDisconnect

from app.main import create_app
from config.settings import SettingsService
from memory.db import Database
from providers.model import ModelChunk
from session.chat import ChatRuntime
from session.registry import MessageContext
from session.ws import ServerConfig

SESSION_OPEN: dict[str, Any] = {
    "type": "session.open",
    "payload": {"characterId": "char-001", "contextWindowTokens": 32768},
}


class _EchoProvider:
    """T2-6 测试替身：把用户输入原样分片回显，可控延迟以便测 cancel。"""

    def __init__(self, *, chunk_delay: float = 0.0, max_chunks: int = 3) -> None:
        self.chunk_delay = chunk_delay
        self.max_chunks = max_chunks

    async def stream(
        self,
        messages: list[dict[str, object]],
        tools: list[dict[str, object]] | None = None,
        params: dict[str, object] | None = None,
    ) -> Any:
        text = str(messages[-1].get("content", ""))
        for part in _split_text(text, self.max_chunks):
            if self.chunk_delay:
                await asyncio.sleep(self.chunk_delay)
            yield ModelChunk(text=part)

    async def aclose(self) -> None:
        return None


def _split_text(text: str, max_chunks: int) -> list[str]:
    if not text:
        return []
    size = max(1, -(-len(text) // max_chunks))
    return [text[start : start + size] for start in range(0, len(text), size)]


def _echo_runtime(tmp_path: Path, *, chunk_delay: float = 0.0) -> ChatRuntime:
    """构造真实 ChatRuntime，但 provider 用回显替身（不碰网络）。"""
    service = SettingsService(Database(tmp_path / "settings.db"))
    service.patch({"base_url": "http://127.0.0.1:8080/v1", "model": "test-model"})
    return ChatRuntime(
        service,
        provider_factory=lambda _config: _EchoProvider(chunk_delay=chunk_delay),
    )


def _open(ws: Any, trace_id: str = "trace-open") -> None:
    ws.send_json({**SESSION_OPEN, "traceId": trace_id})


def _start_chat(ws: Any, text: str, trace_id: str = "trace-chat") -> None:
    ws.send_json({"type": "chat.send", "payload": {"text": text}, "traceId": trace_id})


def _expect_error(ws: Any, trace_id: str, code: str) -> dict[str, Any]:
    message = ws.receive_json()
    assert message["type"] == "error", message
    assert message["traceId"] == trace_id
    payload = message["payload"]
    assert payload["code"] == code
    assert payload["retryable"] is False
    return payload


def _drain_chat(
    ws: Any, trace_id: str | None = None
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    deltas: list[dict[str, Any]] = []
    while True:
        message = ws.receive_json()
        if trace_id is not None:
            assert message["traceId"] == trace_id, message
        msg_type = message["type"]
        if msg_type == "chat.delta":
            deltas.append(message["payload"])
        elif msg_type == "chat.done":
            return deltas, message["payload"]
        else:
            pytest.fail(f"chat 流中出现非预期消息: {message}")


# ---------------------------------------------------------------------------
# 握手
# ---------------------------------------------------------------------------


def test_session_open_then_chat_send_streams_echo(tmp_path: Path) -> None:
    app = create_app(
        config=ServerConfig(chunk_delay_s=0.0),
        chat_runtime=_echo_runtime(tmp_path),
    )
    text = "今天有点累，陪我说说话。"
    with TestClient(app) as client, client.websocket_connect("/ws") as ws:
        _open(ws)
        _start_chat(ws, text, trace_id="trace-turn-1")
        deltas, done = _drain_chat(ws, "trace-turn-1")

    assert 2 <= len(deltas) <= 3
    assert "".join(delta["text"] for delta in deltas) == text
    assert {delta["turnId"] for delta in deltas} == {done["turnId"]}
    assert done["messageId"]
    assert done["toolCalls"] == []


def test_session_open_rejects_blank_character_id() -> None:
    app = create_app(config=ServerConfig(chunk_delay_s=0.0))
    with TestClient(app) as client, client.websocket_connect("/ws") as ws:
        ws.send_json(
            {
                "type": "session.open",
                "payload": {"characterId": "   ", "contextWindowTokens": 32768},
                "traceId": "trace-blank-char",
            }
        )
        payload = _expect_error(ws, "trace-blank-char", "protocol_error")

    assert "characterId" in payload["message"]


def test_session_open_rejects_out_of_range_context_window() -> None:
    app = create_app(config=ServerConfig(chunk_delay_s=0.0))
    with TestClient(app) as client, client.websocket_connect("/ws") as ws:
        ws.send_json(
            {
                "type": "session.open",
                "payload": {"characterId": "char-001", "contextWindowTokens": 512},
                "traceId": "trace-tokens",
            }
        )
        payload = _expect_error(ws, "trace-tokens", "protocol_error")

    assert "contextWindowTokens" in payload["message"]


def test_repeated_session_open_same_character_is_idempotent(tmp_path: Path) -> None:
    app = create_app(
        config=ServerConfig(chunk_delay_s=0.0),
        chat_runtime=_echo_runtime(tmp_path),
    )
    with TestClient(app) as client, client.websocket_connect("/ws") as ws:
        _open(ws, trace_id="trace-open-1")
        _open(ws, trace_id="trace-open-2")
        _start_chat(ws, "再来一次", trace_id="trace-after-repeat")
        deltas, _done = _drain_chat(ws, "trace-after-repeat")

    assert "".join(delta["text"] for delta in deltas) == "再来一次"


# ---------------------------------------------------------------------------
# 分发与错误码
# ---------------------------------------------------------------------------


def test_unknown_message_type_returns_unknown_message() -> None:
    app = create_app(config=ServerConfig(chunk_delay_s=0.0))
    with TestClient(app) as client, client.websocket_connect("/ws") as ws:
        ws.send_json({"type": "chat.unknown", "payload": {}, "traceId": "trace-unknown"})
        payload = _expect_error(ws, "trace-unknown", "unknown_message")

    assert "chat.unknown" in payload["message"]


def test_invalid_payload_returns_protocol_error() -> None:
    app = create_app(config=ServerConfig(chunk_delay_s=0.0))
    with TestClient(app) as client, client.websocket_connect("/ws") as ws:
        _open(ws)
        ws.send_json({"type": "chat.send", "payload": {}, "traceId": "trace-bad-payload"})
        payload = _expect_error(ws, "trace-bad-payload", "protocol_error")

    assert "text" in payload["message"]


def test_business_message_before_handshake_is_rejected() -> None:
    app = create_app(config=ServerConfig(chunk_delay_s=0.0))
    with TestClient(app) as client, client.websocket_connect("/ws") as ws:
        _start_chat(ws, "还没握手", trace_id="trace-no-handshake")
        payload = _expect_error(ws, "trace-no-handshake", "protocol_error")

    assert "session.open" in payload["message"]


def test_message_without_trace_id_gets_generated_trace_id(tmp_path: Path) -> None:
    app = create_app(
        config=ServerConfig(chunk_delay_s=0.0),
        chat_runtime=_echo_runtime(tmp_path),
    )
    with TestClient(app) as client, client.websocket_connect("/ws") as ws:
        _open(ws)
        ws.send_json({"type": "chat.send", "payload": {"text": "自动 trace"}})
        deltas, done = _drain_chat(ws)
        assert all(delta["turnId"] for delta in deltas)
        assert done["turnId"]


def test_unimplemented_protocol_message_returns_unknown_message() -> None:
    app = create_app(config=ServerConfig(chunk_delay_s=0.0))
    with TestClient(app) as client, client.websocket_connect("/ws") as ws:
        _open(ws)
        ws.send_json({"type": "memory.list", "payload": {}, "traceId": "trace-memory"})
        payload = _expect_error(ws, "trace-memory", "unknown_message")

    assert "尚未实现" in payload["message"]


def test_internal_exception_is_masked() -> None:
    app = create_app(config=ServerConfig(chunk_delay_s=0.0))

    async def explode(_ctx: MessageContext, _message: BaseModel) -> None:
        raise RuntimeError("SECRET-marker /internal/path.py")

    app.state.handler_registry.register("action.done", explode)

    with TestClient(app) as client, client.websocket_connect("/ws") as ws:
        _open(ws)
        ws.send_json(
            {"type": "action.done", "payload": {"actionId": "act-1"}, "traceId": "trace-boom"}
        )
        payload = _expect_error(ws, "trace-boom", "internal_error")

    assert "SECRET-marker" not in payload["message"]
    assert "Traceback" not in payload["message"]
    assert "/internal/path.py" not in payload["message"]


# ---------------------------------------------------------------------------
# chat.cancel
# ---------------------------------------------------------------------------


def test_chat_cancel_interrupts_stream(tmp_path: Path) -> None:
    app = create_app(
        config=ServerConfig(chunk_delay_s=0.0),
        chat_runtime=_echo_runtime(tmp_path, chunk_delay=0.2),
    )
    with TestClient(app) as client, client.websocket_connect("/ws") as ws:
        _open(ws)
        _start_chat(ws, "取消这一轮流式回显", trace_id="trace-cancel-turn")

        first = ws.receive_json()
        assert first["type"] == "chat.delta"
        assert first["traceId"] == "trace-cancel-turn"
        turn_id = first["payload"]["turnId"]

        ws.send_json(
            {
                "type": "chat.cancel",
                "payload": {"turnId": turn_id},
                "traceId": "trace-cancel",
            }
        )
        payload = _expect_error(ws, "trace-cancel", "cancelled")
        assert turn_id in payload["message"]

        # 取消后不应再出现本回合的 delta/done；用 ping→pong 验证消息顺序。
        ws.send_json({"type": "ping", "traceId": "trace-after-cancel"})
        while True:
            message = ws.receive_json()
            assert message["type"] not in {"chat.delta", "chat.done"}, message
            if message["type"] == "pong":
                assert message["traceId"] == "trace-after-cancel"
                break


def test_chat_cancel_unknown_turn_returns_not_found() -> None:
    app = create_app(config=ServerConfig(chunk_delay_s=0.0))
    with TestClient(app) as client, client.websocket_connect("/ws") as ws:
        _open(ws)
        ws.send_json(
            {
                "type": "chat.cancel",
                "payload": {"turnId": "turn-missing"},
                "traceId": "trace-missing-turn",
            }
        )
        payload = _expect_error(ws, "trace-missing-turn", "not_found")

    assert "turn-missing" in payload["message"]


# ---------------------------------------------------------------------------
# 心跳
# ---------------------------------------------------------------------------


def test_client_ping_gets_pong_with_same_trace_id() -> None:
    app = create_app(config=ServerConfig(chunk_delay_s=0.0))
    with TestClient(app) as client, client.websocket_connect("/ws") as ws:
        ws.send_json({"type": "ping", "traceId": "trace-ping"})
        assert ws.receive_json() == {"type": "pong", "traceId": "trace-ping"}


def test_server_sends_periodic_heartbeat_ping() -> None:
    app = create_app(
        config=ServerConfig(
            heartbeat_interval_s=0.02,
            heartbeat_timeout_s=5.0,
            chunk_delay_s=0.0,
        )
    )
    with TestClient(app) as client, client.websocket_connect("/ws") as ws:
        _open(ws)
        message = ws.receive_json()
        assert message["type"] == "ping"
        assert message["traceId"]


def test_silence_timeout_closes_with_1001() -> None:
    app = create_app(
        config=ServerConfig(
            heartbeat_interval_s=0.02,
            heartbeat_timeout_s=0.15,
            chunk_delay_s=0.0,
        )
    )
    with (
        TestClient(app) as client,
        client.websocket_connect("/ws") as ws,
        pytest.raises(WebSocketDisconnect) as exc_info,
    ):
        while True:
            ws.receive_json()

    assert exc_info.value.code == 1001


# ---------------------------------------------------------------------------
# 断线重连
# ---------------------------------------------------------------------------


def test_reconnect_after_disconnect_can_open_again(tmp_path: Path) -> None:
    app = create_app(
        config=ServerConfig(chunk_delay_s=0.0),
        chat_runtime=_echo_runtime(tmp_path),
    )
    with TestClient(app) as client:
        with client.websocket_connect("/ws") as ws:
            _open(ws, trace_id="trace-first")
            _start_chat(ws, "第一次连接", trace_id="trace-first-chat")
            _drain_chat(ws, "trace-first-chat")

        with client.websocket_connect("/ws") as ws:
            _open(ws, trace_id="trace-second")
            _start_chat(ws, "重连之后", trace_id="trace-second-chat")
            deltas, done = _drain_chat(ws, "trace-second-chat")

    assert "".join(delta["text"] for delta in deltas) == "重连之后"
    assert done["turnId"]
