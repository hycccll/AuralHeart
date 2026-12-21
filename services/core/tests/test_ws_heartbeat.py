"""WS 心跳与重连测试：client ping→pong、服务端周期 ping、静默 1001、断线重连再握手。

运行（在 services/core 下）::

    uv run pytest -q tests/test_ws_heartbeat.py
"""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from session.ws import ServerConfig
from tests.support_ws import (
    drain_chat,
    make_app,
    open_session,
    plain_app,
    start_chat,
)


def test_client_ping_gets_pong_with_same_trace_id() -> None:
    app = plain_app()
    with TestClient(app) as client, client.websocket_connect("/ws") as ws:
        ws.send_json({"type": "ping", "traceId": "trace-ping"})
        assert ws.receive_json() == {"type": "pong", "traceId": "trace-ping"}


def test_server_sends_periodic_heartbeat_ping() -> None:
    app = plain_app(
        ServerConfig(
            heartbeat_interval_s=0.02,
            heartbeat_timeout_s=5.0,
            chunk_delay_s=0.0,
        )
    )
    with TestClient(app) as client, client.websocket_connect("/ws") as ws:
        open_session(ws)
        message = ws.receive_json()
        if message["type"] == "world.snapshot":
            # session.open 后的房间快照先于第一条心跳到达。
            message = ws.receive_json()
        assert message["type"] == "ping"
        assert message["traceId"]


def test_silence_timeout_closes_with_1001() -> None:
    app = plain_app(
        ServerConfig(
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


def test_reconnect_after_disconnect_can_open_again(tmp_path: Path) -> None:
    app = make_app(tmp_path)
    with TestClient(app) as client:
        with client.websocket_connect("/ws") as ws:
            open_session(ws, trace_id="trace-first")
            start_chat(ws, "第一次连接", trace_id="trace-first-chat")
            drain_chat(ws, "trace-first-chat")

        with client.websocket_connect("/ws") as ws:
            open_session(ws, trace_id="trace-second")
            start_chat(ws, "重连之后", trace_id="trace-second-chat")
            deltas, done = drain_chat(ws, "trace-second-chat")

    assert "".join(delta["text"] for delta in deltas) == "重连之后"
    assert done["turnId"]
