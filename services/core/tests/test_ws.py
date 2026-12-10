"""/ws 最小 WebSocket 测试：连接、hello、ping→pong、文本 echo。

TestClient 为进程内 ASGI 调用，不占用任何 TCP 端口。
"""

import json

from fastapi.testclient import TestClient

from app.main import app


def test_ws_connect_sends_hello() -> None:
    with TestClient(app) as client, client.websocket_connect("/ws") as ws:
        hello = ws.receive_json()
        assert hello["type"] == "hello"
        assert "version" in hello


def test_ws_ping_pong() -> None:
    with TestClient(app) as client, client.websocket_connect("/ws") as ws:
        ws.receive_json()  # hello
        ws.send_text(json.dumps({"type": "ping"}))
        assert ws.receive_json() == {"type": "pong"}


def test_ws_echo_text() -> None:
    with TestClient(app) as client, client.websocket_connect("/ws") as ws:
        ws.receive_json()  # hello
        ws.send_text("你好，聆心")
        assert ws.receive_json() == {"type": "echo", "text": "你好，聆心"}
