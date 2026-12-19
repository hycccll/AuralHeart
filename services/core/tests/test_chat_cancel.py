"""T2-6：chat.cancel 真正中断上游流（不是只停发帧）。

用自定义 ``httpx2.AsyncByteStream`` 模拟无限 SSE；被关闭时置位事件，证明
``chat.cancel`` 让 CancelledError 穿透到 httpx 流并用 ``stream.aclose`` 关闭请求。
"""

from __future__ import annotations

import asyncio
import json
import threading
from collections.abc import AsyncIterator
from pathlib import Path

import httpx2

from tests.support_chat import (
    app_for,
    open_session,
    runtime,
    send_chat,
)


class _InfiniteSSEStream(httpx2.AsyncByteStream):
    """无限 SSE 字节流；被关闭时置位事件（证明请求真的被中断）。"""

    def __init__(self, closed: threading.Event) -> None:
        self._closed = closed

    async def __aiter__(self) -> AsyncIterator[bytes]:
        line = (
            "data: "
            + json.dumps({"choices": [{"delta": {"content": "啪"}}]}, ensure_ascii=False)
            + "\n\n"
        ).encode()
        while True:
            yield line
            await asyncio.sleep(0.02)

    async def aclose(self) -> None:
        self._closed.set()


def test_cancel_interrupts_upstream_stream(tmp_path: Path) -> None:
    upstream_closed = threading.Event()

    def handler(request: httpx2.Request) -> httpx2.Response:
        return httpx2.Response(
            200,
            headers={"content-type": "text/event-stream"},
            stream=_InfiniteSSEStream(upstream_closed),
        )

    runtime_ = runtime(tmp_path, transport=httpx2.MockTransport(handler))

    with app_for(runtime_) as client, client.websocket_connect("/ws") as ws:
        open_session(ws)
        send_chat(ws, "讲个很长很长的故事", trace_id="trace-cancel")
        accepted = ws.receive_json()
        assert accepted["type"] == "chat.accepted"
        turn_id = accepted["payload"]["turnId"]
        first = ws.receive_json()
        assert first["type"] == "chat.delta"
        assert first["payload"]["turnId"] == turn_id

        ws.send_json(
            {
                "type": "chat.cancel",
                "payload": {"turnId": turn_id},
                "traceId": "trace-cancel-ack",
            }
        )
        # 取消处理前已排队的 delta 可能先到；跳过并确认它们仍属于同一 turn。
        while True:
            message = ws.receive_json()
            if message["type"] == "chat.delta":
                assert message["payload"]["turnId"] == turn_id
                continue
            assert message["traceId"] == "trace-cancel-ack", message
            assert message["type"] == "error", message
            cancelled = message["payload"]
            break
        assert cancelled["code"] == "cancelled"

        # 取消后上游连接必须被真正关闭（httpx 调用了 stream.aclose）。
        assert upstream_closed.wait(2.0), "取消后上游 SSE 连接没有被关闭"

        # 取消生效前已排队的 delta 可能还在管道里；但绝不能再有 done。
        # 用 ping→pong 验证 server 已处理完取消。
        ws.send_json({"type": "ping", "traceId": "trace-after-cancel"})
        while True:
            message = ws.receive_json()
            assert message["type"] != "chat.done", message
            if message["type"] == "pong":
                assert message["traceId"] == "trace-after-cancel"
                break
            assert message["type"] == "chat.delta", message
