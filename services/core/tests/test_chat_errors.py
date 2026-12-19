"""T2-6：chat.send 的错误映射（设置缺失 / 连接失败 / 404 / 超时）。

共享假 upstream 与 WS 工具见 ``tests/support_chat.py``。
"""

from __future__ import annotations

from pathlib import Path

import httpx2

from config.settings import SettingsService
from memory.db import Database
from providers.errors import CONNECT_FAILED_MESSAGE, TIMEOUT_MESSAGE
from providers.provider import ModelConfig, ModelProvider
from session.chat import ChatRuntime
from tests.support_chat import (
    MODEL,
    app_for,
    closed_port,
    expect_error,
    make_settings,
    open_session,
    runtime,
    send_chat,
    upstream,
)


def test_missing_settings_returns_invalid_settings(tmp_path: Path) -> None:
    runtime_ = ChatRuntime(SettingsService(Database(tmp_path / "empty.db")))

    with app_for(runtime_) as client, client.websocket_connect("/ws") as ws:
        open_session(ws)
        send_chat(ws, "你好")
        error = expect_error(ws)

    assert error["code"] == "invalid_settings"
    assert "base_url" in error["message"]
    assert error["retryable"] is False


def test_connection_failure_returns_readable_error(tmp_path: Path) -> None:
    port = closed_port()
    service = make_settings(tmp_path, base_url=f"http://127.0.0.1:{port}/v1")

    def factory(config: ModelConfig) -> ModelProvider:
        # 测试里缩短超时，避免连接阶段等默认 60s。
        return ModelProvider(
            ModelConfig(base_url=config.base_url, model=config.model, timeout_s=2.0)
        )

    runtime_ = ChatRuntime(service, provider_factory=factory)

    with app_for(runtime_) as client, client.websocket_connect("/ws") as ws:
        open_session(ws)
        send_chat(ws, "你好")
        error = expect_error(ws)

    assert error["code"] == "model_unavailable"
    # 闭合端口在部分环境会表现为连接超时：两种可读的连接失败文案都接受。
    assert error["message"] in {CONNECT_FAILED_MESSAGE, TIMEOUT_MESSAGE}
    assert error["retryable"] is True


def test_http_404_returns_readable_error_with_model_name(tmp_path: Path) -> None:
    upstream_app = upstream([], status=404)

    with (
        app_for(runtime(tmp_path, upstream_app)) as client,
        client.websocket_connect("/ws") as ws,
    ):
        open_session(ws)
        send_chat(ws, "你好")
        error = expect_error(ws)

    assert error["code"] == "model_unavailable"
    assert MODEL in error["message"]
    assert "不存在" in error["message"]


def test_timeout_returns_readable_error(tmp_path: Path) -> None:
    def handler(request: httpx2.Request) -> httpx2.Response:
        raise httpx2.ReadTimeout("slow", request=request)

    with (
        app_for(runtime(tmp_path, transport=httpx2.MockTransport(handler))) as client,
        client.websocket_connect("/ws") as ws,
    ):
        open_session(ws)
        send_chat(ws, "你好")
        error = expect_error(ws)

    assert error["code"] == "model_unavailable"
    assert error["message"] == TIMEOUT_MESSAGE
