"""T2-1 ModelProvider 错误映射测试：连接拒绝/401/404（模型名不存在）/超时/脱敏文案。

运行（在 services/core 下）::

    uv run pytest -q tests/test_provider_errors.py
"""

from __future__ import annotations

import asyncio
import socket

import httpx2
import pytest

from providers.errors import (
    CONNECT_FAILED_MESSAGE,
    TIMEOUT_MESSAGE,
    ModelError,
    redact_secret,
)
from providers.provider import ModelProvider
from tests.support_provider import TEST_KEY, collect, config


def _closed_local_port() -> int:
    """拿一个刚关闭的本地端口，保证连接被拒绝。"""
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])
    finally:
        sock.close()


def test_connection_error_maps_to_user_readable_message() -> None:
    def handler(request: httpx2.Request) -> httpx2.Response:
        raise httpx2.ConnectError("connection refused", request=request)

    provider = ModelProvider(config(), transport=httpx2.MockTransport(handler))

    with pytest.raises(ModelError) as exc_info:
        asyncio.run(collect(provider))

    assert str(exc_info.value) == CONNECT_FAILED_MESSAGE
    assert exc_info.value.retryable is True


def test_timeout_raises_readable_retryable_error() -> None:
    def handler(request: httpx2.Request) -> httpx2.Response:
        raise httpx2.ReadTimeout("upstream timed out", request=request)

    provider = ModelProvider(config(), transport=httpx2.MockTransport(handler))

    with pytest.raises(ModelError) as exc_info:
        asyncio.run(collect(provider))

    assert str(exc_info.value) == TIMEOUT_MESSAGE
    assert exc_info.value.retryable is True


def test_real_local_connection_refused_is_readable() -> None:
    """真实本地地址（端口未开）→ 可读中文提示，而不是把栈抛给用户。

    部分 Windows 防火墙/沙箱环境会把“闭合端口”表现为连接超时而不是拒绝，
    两者都是可读、可重试的连接失败，这里都接受。
    """
    port = _closed_local_port()
    provider = ModelProvider(
        config(base_url=f"http://127.0.0.1:{port}/v1", timeout_s=2.0),
    )

    with pytest.raises(ModelError) as exc_info:
        asyncio.run(collect(provider))

    assert str(exc_info.value) in {CONNECT_FAILED_MESSAGE, TIMEOUT_MESSAGE}
    assert "Traceback" not in str(exc_info.value)
    assert TEST_KEY not in str(exc_info.value)
    assert exc_info.value.retryable is True


def test_http_401_is_readable_and_redacts_key() -> None:
    def handler(request: httpx2.Request) -> httpx2.Response:
        return httpx2.Response(
            401,
            json={"error": {"message": f"invalid key {TEST_KEY}"}},
            request=request,
        )

    provider = ModelProvider(config(), transport=httpx2.MockTransport(handler))

    with pytest.raises(ModelError) as exc_info:
        asyncio.run(collect(provider))

    message = str(exc_info.value)
    assert "鉴权" in message
    assert TEST_KEY not in message
    assert exc_info.value.retryable is False


def test_http_error_is_readable_for_model_misconfiguration() -> None:
    def handler(request: httpx2.Request) -> httpx2.Response:
        return httpx2.Response(404, json={"error": {"message": "not found"}}, request=request)

    provider = ModelProvider(
        config(model="missing-model"),
        transport=httpx2.MockTransport(handler),
    )

    with pytest.raises(ModelError) as exc_info:
        asyncio.run(collect(provider))

    message = str(exc_info.value)
    assert "missing-model" in message
    assert "不存在" in message
    assert exc_info.value.status_code == 404
    assert exc_info.value.retryable is False


def test_redact_secret_keeps_empty_secret() -> None:
    assert redact_secret("abc", "") == "abc"
    assert redact_secret(f"key={TEST_KEY}", TEST_KEY) == "key=***"
