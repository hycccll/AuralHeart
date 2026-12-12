"""T2-6 测试：chat.send → ModelProvider 流式链路、feeling 剥离、cancel 真中断、错误映射。

全部用进程内假 upstream（Starlette + httpx2 ASGITransport），不碰真实网络。

运行（在 services/core 下）::

    uv run pytest -q tests/test_chat_runtime.py
"""

from __future__ import annotations

import asyncio
import json
import socket
import threading
from collections.abc import AsyncIterator, Sequence
from pathlib import Path
from typing import Any

import httpx2
import pytest
from fastapi.testclient import TestClient
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse, Response, StreamingResponse
from starlette.routing import Route

from app.main import create_app
from config.settings import SettingsService
from memory.db import Database
from providers.model import (
    CONNECT_FAILED_MESSAGE,
    TIMEOUT_MESSAGE,
    ModelConfig,
    ModelProvider,
)
from session.chat import ChatRuntime
from session.ws import ServerConfig

SESSION_OPEN: dict[str, Any] = {
    "type": "session.open",
    "payload": {"characterId": "char-001", "contextWindowTokens": 32768},
}
BASE_URL = "http://fake-upstream/v1"
MODEL = "fake-model"


# ---------------------------------------------------------------------------
# 假 upstream / runtime 装配
# ---------------------------------------------------------------------------


def _sse(events: Sequence[dict[str, Any] | str]) -> list[str]:
    """把事件列表转成 SSE 文本分片；以 ``:`` 开头的字符串按注释行原样输出。"""
    chunks: list[str] = []
    for event in events:
        if isinstance(event, str) and event.startswith(":"):
            chunks.append(f"{event}\n\n")
            continue
        data = event if isinstance(event, str) else json.dumps(event, ensure_ascii=False)
        chunks.append(f"data: {data}\n\n")
    chunks.append("data: [DONE]\n\n")
    return chunks


def _delta(**delta: Any) -> dict[str, Any]:
    return {"choices": [{"delta": delta}]}


def _finish(reason: str) -> dict[str, Any]:
    return {"choices": [{"delta": {}, "finish_reason": reason}]}


def _upstream(chunks: Sequence[str], *, status: int = 200) -> Starlette:
    async def endpoint(request: Request) -> Response:
        if status >= 400:
            return JSONResponse({"error": {"message": "model not found"}}, status_code=status)

        async def generate() -> Any:
            for chunk in chunks:
                yield chunk

        return StreamingResponse(generate(), media_type="text/event-stream")

    return Starlette(routes=[Route("/v1/chat/completions", endpoint, methods=["POST"])])


def _settings(tmp_path: Path, *, base_url: str = BASE_URL, model: str = MODEL) -> SettingsService:
    service = SettingsService(Database(tmp_path / "settings.db"))
    service.patch({"base_url": base_url, "model": model})
    return service


def _runtime(
    tmp_path: Path,
    upstream: Starlette | None = None,
    *,
    base_url: str = BASE_URL,
    transport: httpx2.AsyncBaseTransport | None = None,
) -> ChatRuntime:
    service = _settings(tmp_path, base_url=base_url)

    def factory(config: ModelConfig) -> ModelProvider:
        if transport is not None:
            return ModelProvider(config, transport=transport)
        assert upstream is not None
        return ModelProvider(config, transport=httpx2.ASGITransport(app=upstream))

    return ChatRuntime(service, provider_factory=factory)


def _app(runtime: ChatRuntime) -> TestClient:
    return TestClient(create_app(config=ServerConfig(chunk_delay_s=0.0), chat_runtime=runtime))


def _open(ws: Any) -> None:
    ws.send_json({**SESSION_OPEN, "traceId": "trace-open"})


def _send(ws: Any, text: str, trace_id: str = "trace-chat") -> None:
    ws.send_json({"type": "chat.send", "payload": {"text": text}, "traceId": trace_id})


def _drain(ws: Any, trace_id: str = "trace-chat") -> tuple[list[str], dict[str, Any]]:
    deltas: list[str] = []
    while True:
        message = ws.receive_json()
        assert message["traceId"] == trace_id, message
        if message["type"] == "chat.delta":
            deltas.append(message["payload"]["text"])
        elif message["type"] == "chat.done":
            return deltas, message["payload"]
        else:
            pytest.fail(f"流中出现非预期消息: {message}")


def _expect_error(ws: Any, trace_id: str = "trace-chat") -> dict[str, Any]:
    message = ws.receive_json()
    assert message["traceId"] == trace_id, message
    assert message["type"] == "error", message
    return message["payload"]


def _closed_port() -> int:
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])
    finally:
        sock.close()


# ---------------------------------------------------------------------------
# 正常流式：只推 content、剥离 feeling、done 带 messageId + finishReason
# ---------------------------------------------------------------------------


def test_chat_send_streams_content_only_and_strips_feeling(tmp_path: Path) -> None:
    feeling = (
        '<!--feeling {"emotion":"calm","trust":0.8,'
        '"attachment":0.7,"security":0.6,"connection":0.9}-->'
    )
    upstream = _upstream(
        _sse(
            [
                ": keep-alive",
                _delta(reasoning_content="（先想一想）"),
                _delta(content="你"),
                _delta(content=f"好{feeling}呀"),
                _finish("stop"),
            ]
        )
    )

    with _app(_runtime(tmp_path, upstream)) as client, client.websocket_connect("/ws") as ws:
        _open(ws)
        _send(ws, "你好")
        deltas, done = _drain(ws)

    visible = "".join(deltas)
    assert visible == "你好呀"
    # reasoning 与 feeling 原文都不得进入聊天正文。
    assert "先想一想" not in visible
    assert "feeling" not in visible
    assert "calm" not in visible
    assert done["messageId"]
    assert done["toolCalls"] == []
    assert done["finishReason"] == "stop"


# ---------------------------------------------------------------------------
# 空回复 / 只有 reasoning：也要发 chat.done，不能静默
# ---------------------------------------------------------------------------


def test_empty_reply_still_sends_chat_done(tmp_path: Path) -> None:
    upstream = _upstream(_sse([]))

    with _app(_runtime(tmp_path, upstream)) as client, client.websocket_connect("/ws") as ws:
        _open(ws)
        _send(ws, "说点什么")
        deltas, done = _drain(ws)

    assert deltas == []
    assert done["messageId"]
    assert "finishReason" not in done  # 上游没给 finish_reason 时省略


def test_reasoning_only_still_sends_chat_done(tmp_path: Path) -> None:
    upstream = _upstream(_sse([_delta(reasoning_content="只有思考"), _finish("stop")]))

    with _app(_runtime(tmp_path, upstream)) as client, client.websocket_connect("/ws") as ws:
        _open(ws)
        _send(ws, "说说看")
        deltas, done = _drain(ws)

    assert deltas == []
    assert done["finishReason"] == "stop"


# ---------------------------------------------------------------------------
# 错误映射：设置缺失 / 连接失败 / 404 / 超时
# ---------------------------------------------------------------------------


def test_missing_settings_returns_invalid_settings(tmp_path: Path) -> None:
    runtime = ChatRuntime(SettingsService(Database(tmp_path / "empty.db")))

    with _app(runtime) as client, client.websocket_connect("/ws") as ws:
        _open(ws)
        _send(ws, "你好")
        error = _expect_error(ws)

    assert error["code"] == "invalid_settings"
    assert "base_url" in error["message"]
    assert error["retryable"] is False


def test_connection_failure_returns_readable_error(tmp_path: Path) -> None:
    port = _closed_port()
    service = _settings(tmp_path, base_url=f"http://127.0.0.1:{port}/v1")

    def factory(config: ModelConfig) -> ModelProvider:
        # 测试里缩短超时，避免连接阶段等默认 60s。
        return ModelProvider(
            ModelConfig(
                base_url=config.base_url,
                model=config.model,
                timeout_s=2.0,
            )
        )

    runtime = ChatRuntime(service, provider_factory=factory)

    with _app(runtime) as client, client.websocket_connect("/ws") as ws:
        _open(ws)
        _send(ws, "你好")
        error = _expect_error(ws)

    assert error["code"] == "model_unavailable"
    assert error["message"] == CONNECT_FAILED_MESSAGE
    assert error["retryable"] is True


def test_http_404_returns_readable_error_with_model_name(tmp_path: Path) -> None:
    upstream = _upstream([], status=404)

    with _app(_runtime(tmp_path, upstream)) as client, client.websocket_connect("/ws") as ws:
        _open(ws)
        _send(ws, "你好")
        error = _expect_error(ws)

    assert error["code"] == "model_unavailable"
    assert MODEL in error["message"]
    assert "不存在" in error["message"]


def test_timeout_returns_readable_error(tmp_path: Path) -> None:
    def handler(request: httpx2.Request) -> httpx2.Response:
        raise httpx2.ReadTimeout("slow", request=request)

    with (
        _app(_runtime(tmp_path, transport=httpx2.MockTransport(handler))) as client,
        client.websocket_connect("/ws") as ws,
    ):
        _open(ws)
        _send(ws, "你好")
        error = _expect_error(ws)

    assert error["code"] == "model_unavailable"
    assert error["message"] == TIMEOUT_MESSAGE


# ---------------------------------------------------------------------------
# cancel 真中断上游流（不是只停发帧）
# ---------------------------------------------------------------------------


def test_cancel_interrupts_upstream_stream(tmp_path: Path) -> None:
    """cancel 必须真正关闭上游流（httpx stream.aclose 被调用），而不是只停发帧。"""
    upstream_closed = threading.Event()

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

    def handler(request: httpx2.Request) -> httpx2.Response:
        return httpx2.Response(
            200,
            headers={"content-type": "text/event-stream"},
            stream=_InfiniteSSEStream(upstream_closed),
        )

    runtime = _runtime(tmp_path, transport=httpx2.MockTransport(handler))

    with _app(runtime) as client, client.websocket_connect("/ws") as ws:
        _open(ws)
        _send(ws, "讲个很长很长的故事", trace_id="trace-cancel")
        first = ws.receive_json()
        assert first["type"] == "chat.delta"
        turn_id = first["payload"]["turnId"]

        ws.send_json(
            {
                "type": "chat.cancel",
                "payload": {"turnId": turn_id},
                "traceId": "trace-cancel-ack",
            }
        )
        cancelled = _expect_error(ws, "trace-cancel-ack")
        assert cancelled["code"] == "cancelled"

        # 取消后上游连接必须被真正关闭（httpx 调用了 stream.aclose）。
        assert upstream_closed.wait(2.0), "取消后上游 SSE 连接没有被关闭"

        # 不应再有本回合的 delta/done；用 ping→pong 验证顺序。
        ws.send_json({"type": "ping", "traceId": "trace-after-cancel"})
        while True:
            message = ws.receive_json()
            assert message["type"] not in {"chat.delta", "chat.done"}, message
            if message["type"] == "pong":
                assert message["traceId"] == "trace-after-cancel"
                break
