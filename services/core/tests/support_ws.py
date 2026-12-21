"""WS 服务端测试共享工具：假 provider、App/WS 构造、收发帧小工具。

T-S2 从 ``test_ws.py`` 拆出；本文件不是测试模块（只被 ``test_ws_*.py`` 导入）。
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI

from app.main import create_app
from config.settings import SettingsService
from memory.db import Database
from providers.sse import ModelChunk
from session.chat import ChatRuntime
from session.ws import ServerConfig

SESSION_OPEN: dict[str, Any] = {
    "type": "session.open",
    "payload": {"characterId": "char-001", "contextWindowTokens": 32768},
}


class EchoProvider:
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
        for part in split_text(text, self.max_chunks):
            if self.chunk_delay:
                await asyncio.sleep(self.chunk_delay)
            yield ModelChunk(text=part)

    async def aclose(self) -> None:
        return None


def split_text(text: str, max_chunks: int) -> list[str]:
    if not text:
        return []
    size = max(1, -(-len(text) // max_chunks))
    return [text[start : start + size] for start in range(0, len(text), size)]


def echo_runtime(tmp_path: Path, *, chunk_delay: float = 0.0) -> ChatRuntime:
    """构造真实 ChatRuntime，但 provider 用回显替身（不碰网络）。"""
    service = SettingsService(Database(tmp_path / "settings.db"))
    service.patch(
        {
            "base_url": "http://127.0.0.1:8080/v1",
            "model": "test-model",
            "reply_debounce_ms": 0,
        }
    )
    return ChatRuntime(
        service,
        provider_factory=lambda _config: EchoProvider(chunk_delay=chunk_delay),
    )


def make_app(
    tmp_path: Path,
    *,
    chat_chunk_delay: float = 0.0,
    config: ServerConfig | None = None,
) -> FastAPI:
    """带回显聊天运行时的 App（聊天链路用例用）。"""
    return create_app(
        config=config
        if config is not None
        else ServerConfig(chunk_delay_s=0.0, bubble_delay_s=0.0),
        chat_runtime=echo_runtime(tmp_path, chunk_delay=chat_chunk_delay),
    )


def plain_app(config: ServerConfig | None = None) -> FastAPI:
    """不挂聊天运行时的 App（只测握手/分发/心跳等非聊天路径）。"""
    return create_app(
        config=config if config is not None else ServerConfig(chunk_delay_s=0.0, bubble_delay_s=0.0)
    )


def open_session(ws: Any, trace_id: str = "trace-open") -> None:
    ws.send_json({**SESSION_OPEN, "traceId": trace_id})


def start_chat(ws: Any, text: str, trace_id: str = "trace-chat") -> None:
    ws.send_json({"type": "chat.send", "payload": {"text": text}, "traceId": trace_id})


def expect_error(ws: Any, trace_id: str, code: str) -> dict[str, Any]:
    message = ws.receive_json()
    # session.open 成功后，有 world 的 App 会先发一条只读 world.snapshot；它不是 test 的目标错误帧。
    while message["type"] in ("chat.accepted", "world.snapshot"):
        message = ws.receive_json()
    assert message["type"] == "error", message
    assert message["traceId"] == trace_id
    payload = message["payload"]
    assert payload["code"] == code
    assert payload["retryable"] is False
    return payload


def drain_chat(ws: Any, trace_id: str | None = None) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    deltas: list[dict[str, Any]] = []
    while True:
        message = ws.receive_json()
        if trace_id is not None:
            assert message["traceId"] == trace_id, message
        msg_type = message["type"]
        if msg_type == "chat.delta":
            deltas.append(message["payload"])
        elif msg_type == "chat.accepted":
            continue
        elif msg_type == "chat.done":
            return deltas, message["payload"]
        else:
            pytest.fail(f"chat 流中出现非预期消息: {message}")
