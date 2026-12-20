"""T2-6 chat 运行测试共享工具：假 upstream、runtime 装配、WS 帧读取。

本文件不是测试模块（pytest 只收集 ``test_*.py``），只被 chat 相关测试导入。
"""

from __future__ import annotations

import json
import socket
from collections.abc import Sequence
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
from providers.provider import ModelConfig, ModelProvider
from session.chat import ChatRuntime
from session.ws import ServerConfig

SESSION_OPEN: dict[str, Any] = {
    "type": "session.open",
    "payload": {"characterId": "char-001", "contextWindowTokens": 32768},
}
BASE_URL = "http://fake-upstream/v1"
MODEL = "fake-model"


# ---------------------------------------------------------------------------
# 假 upstream
# ---------------------------------------------------------------------------


def sse(events: Sequence[dict[str, Any] | str]) -> list[str]:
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


def delta(**fields: Any) -> dict[str, Any]:
    return {"choices": [{"delta": fields}]}


def finish(reason: str) -> dict[str, Any]:
    return {"choices": [{"delta": {}, "finish_reason": reason}]}


def upstream(chunks: Sequence[str], *, status: int = 200) -> Starlette:
    async def endpoint(request: Request) -> Response:
        if status >= 400:
            return JSONResponse({"error": {"message": "model not found"}}, status_code=status)

        async def generate() -> Any:
            for chunk in chunks:
                yield chunk

        return StreamingResponse(generate(), media_type="text/event-stream")

    return Starlette(routes=[Route("/v1/chat/completions", endpoint, methods=["POST"])])


# ---------------------------------------------------------------------------
# runtime / app 装配
# ---------------------------------------------------------------------------


def make_settings(
    tmp_path: Path, *, base_url: str = BASE_URL, model: str = MODEL
) -> SettingsService:
    service = SettingsService(Database(tmp_path / "settings.db"))
    # 测试不等待真实的 1.2s 聚合窗口；生产默认仍是 1200ms。
    service.patch({"base_url": base_url, "model": model, "reply_debounce_ms": 0})
    return service


def runtime(
    tmp_path: Path,
    upstream_app: Starlette | None = None,
    *,
    base_url: str = BASE_URL,
    transport: httpx2.AsyncBaseTransport | None = None,
) -> ChatRuntime:
    service = make_settings(tmp_path, base_url=base_url)

    def factory(config: ModelConfig) -> ModelProvider:
        if transport is not None:
            return ModelProvider(config, transport=transport)
        assert upstream_app is not None
        return ModelProvider(config, transport=httpx2.ASGITransport(app=upstream_app))

    return ChatRuntime(service, provider_factory=factory)


def app_for(runtime_: ChatRuntime) -> TestClient:
    return TestClient(
        create_app(
            config=ServerConfig(chunk_delay_s=0.0, bubble_delay_s=0.0), chat_runtime=runtime_
        )
    )


# ---------------------------------------------------------------------------
# WS 交互
# ---------------------------------------------------------------------------


def open_session(ws: Any) -> None:
    ws.send_json({**SESSION_OPEN, "traceId": "trace-open"})


def send_chat(ws: Any, text: str, trace_id: str = "trace-chat") -> None:
    ws.send_json({"type": "chat.send", "payload": {"text": text}, "traceId": trace_id})


def drain_chat(ws: Any, trace_id: str = "trace-chat") -> tuple[list[str], dict[str, Any]]:
    deltas: list[str] = []
    while True:
        message = ws.receive_json()
        assert message["traceId"] == trace_id, message
        if message["type"] == "chat.delta":
            deltas.append(message["payload"]["text"])
        elif message["type"] == "chat.accepted":
            continue
        elif message["type"] == "chat.done":
            return deltas, message["payload"]
        else:
            pytest.fail(f"流中出现非预期消息: {message}")


def expect_error(ws: Any, trace_id: str = "trace-chat") -> dict[str, Any]:
    message = ws.receive_json()
    while message["type"] == "chat.accepted":
        message = ws.receive_json()
    assert message["traceId"] == trace_id, message
    assert message["type"] == "error", message
    return message["payload"]


def closed_port() -> int:
    """拿一个刚关闭的本地端口，保证连接被拒绝。"""
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])
    finally:
        sock.close()
