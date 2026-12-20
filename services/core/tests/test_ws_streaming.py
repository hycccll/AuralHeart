"""WS 聊天流式与取消测试：chat.send 回显帧序列、自动 traceId、cancel 中断与未知回合。

运行（在 services/core 下）::

    uv run pytest -q tests/test_ws_streaming.py
"""

from __future__ import annotations

import time
from pathlib import Path

from fastapi.testclient import TestClient

from session.ws import ServerConfig
from tests.support_ws import (
    drain_chat,
    expect_error,
    make_app,
    open_session,
    plain_app,
    start_chat,
)


def test_session_open_then_chat_send_streams_echo(tmp_path: Path) -> None:
    app = make_app(tmp_path)
    text = "今天有点累，陪我说说话。"
    with TestClient(app) as client, client.websocket_connect("/ws") as ws:
        open_session(ws)
        start_chat(ws, text, trace_id="trace-turn-1")
        deltas, done = drain_chat(ws, "trace-turn-1")

    # 句末标点可能被分隔器暂扣到下一片确认，因此同一句会多一个正文 delta；仍是同一气泡。
    assert 2 <= len(deltas) <= 4
    assert "".join(delta["text"] for delta in deltas) == text
    assert {delta["turnId"] for delta in deltas} == {done["turnId"]}
    assert done["messageId"]
    assert done["toolCalls"] == []


def test_message_without_trace_id_gets_generated_trace_id(tmp_path: Path) -> None:
    app = make_app(tmp_path)
    with TestClient(app) as client, client.websocket_connect("/ws") as ws:
        open_session(ws)
        ws.send_json({"type": "chat.send", "payload": {"text": "自动 trace"}})
        deltas, done = drain_chat(ws)
        assert all(delta["turnId"] for delta in deltas)
        assert done["turnId"]


def test_chat_cancel_interrupts_stream(tmp_path: Path) -> None:
    app = make_app(tmp_path, chat_chunk_delay=0.2)
    with TestClient(app) as client, client.websocket_connect("/ws") as ws:
        open_session(ws)
        start_chat(ws, "取消这一轮流式回显", trace_id="trace-cancel-turn")

        message = ws.receive_json()
        assert message["type"] == "chat.accepted"
        assert message["traceId"] == "trace-cancel-turn"
        turn_id = message["payload"]["turnId"]
        first = ws.receive_json()
        assert first["type"] == "chat.delta"
        assert first["payload"]["turnId"] == turn_id

        ws.send_json(
            {
                "type": "chat.cancel",
                "payload": {"turnId": turn_id},
                "traceId": "trace-cancel",
            }
        )
        payload = expect_error(ws, "trace-cancel", "cancelled")
        assert turn_id in payload["message"]

        # 取消后不应再出现本回合的 delta/done；用 ping→pong 验证消息顺序。
        ws.send_json({"type": "ping", "traceId": "trace-after-cancel"})
        while True:
            message = ws.receive_json()
            assert message["type"] != "chat.done", message
            if message["type"] == "pong":
                assert message["traceId"] == "trace-after-cancel"
                break
            assert message["type"] == "chat.delta", message


def test_chat_cancel_unknown_turn_returns_not_found() -> None:
    app = plain_app()
    with TestClient(app) as client, client.websocket_connect("/ws") as ws:
        open_session(ws)
        ws.send_json(
            {
                "type": "chat.cancel",
                "payload": {"turnId": "turn-missing"},
                "traceId": "trace-missing-turn",
            }
        )
        payload = expect_error(ws, "trace-missing-turn", "not_found")

    assert "turn-missing" in payload["message"]


def test_multiple_bubbles_are_paced_by_bubble_delay(tmp_path: Path) -> None:
    app = make_app(
        tmp_path,
        config=ServerConfig(chunk_delay_s=0.0, bubble_delay_s=0.15),
    )
    with TestClient(app) as client, client.websocket_connect("/ws") as ws:
        open_session(ws)
        start_chat(ws, "第一句。第二句。", trace_id="trace-paced")
        first_seen: dict[str, float] = {}
        while True:
            message = ws.receive_json()
            if message["type"] == "chat.delta":
                payload = message["payload"]
                first_seen.setdefault(payload["messageId"], time.monotonic())
            elif message["type"] == "chat.done":
                done = message["payload"]
                break
            else:
                assert message["type"] == "chat.accepted", message

    assert len(first_seen) == 2
    assert len(done["messageIds"]) == 2
    first, second = sorted(first_seen.values())
    assert second - first >= 0.12
