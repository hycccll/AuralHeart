"""T2-6：chat.send 流式正文（只推 content）、feeling 剥离、空回复也发 done。

共享假 upstream 与 WS 工具见 ``tests/support_chat.py``；错误映射与 cancel 分别在
``tests/test_chat_errors.py`` / ``tests/test_chat_cancel.py``。
"""

from __future__ import annotations

from pathlib import Path

from tests.support_chat import (
    app_for,
    delta,
    drain_chat,
    finish,
    open_session,
    runtime,
    send_chat,
    sse,
    upstream,
)


def test_chat_send_streams_content_only_and_strips_feeling(tmp_path: Path) -> None:
    feeling = (
        '<!--feeling {"emotion":"calm","trust":0.8,'
        '"attachment":0.7,"security":0.6,"connection":0.9}-->'
    )
    upstream_app = upstream(
        sse(
            [
                ": keep-alive",
                delta(reasoning_content="（先想一想）"),
                delta(content="你"),
                delta(content=f"好{feeling}呀"),
                finish("stop"),
            ]
        )
    )

    with (
        app_for(runtime(tmp_path, upstream_app)) as client,
        client.websocket_connect("/ws") as ws,
    ):
        open_session(ws)
        send_chat(ws, "你好")
        deltas, done = drain_chat(ws)

    visible = "".join(deltas)
    assert visible == "你好呀"
    # reasoning 与 feeling 原文都不得进入聊天正文。
    assert "先想一想" not in visible
    assert "feeling" not in visible
    assert "calm" not in visible
    assert done["messageId"]
    assert done["toolCalls"] == []
    assert done["finishReason"] == "stop"


def test_empty_reply_still_sends_chat_done(tmp_path: Path) -> None:
    upstream_app = upstream(sse([]))

    with (
        app_for(runtime(tmp_path, upstream_app)) as client,
        client.websocket_connect("/ws") as ws,
    ):
        open_session(ws)
        send_chat(ws, "说点什么")
        deltas, done = drain_chat(ws)

    assert deltas == []
    assert done["messageId"]
    assert "finishReason" not in done  # 上游没给 finish_reason 时省略


def test_reasoning_only_still_sends_chat_done(tmp_path: Path) -> None:
    upstream_app = upstream(sse([delta(reasoning_content="只有思考"), finish("stop")]))

    with (
        app_for(runtime(tmp_path, upstream_app)) as client,
        client.websocket_connect("/ws") as ws,
    ):
        open_session(ws)
        send_chat(ws, "说说看")
        deltas, done = drain_chat(ws)

    assert deltas == []
    assert done["finishReason"] == "stop"
