"""ModelProvider 测试共享工具：假 upstream、配置/请求构造、流式收集。

T-S2 从 ``test_model_provider.py`` 拆出；本文件不是测试模块（只被
``test_provider_*.py`` 导入）。
"""

from __future__ import annotations

import json
from collections.abc import AsyncIterator, Sequence
from typing import Any

import httpx2
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse, Response, StreamingResponse
from starlette.routing import Route

from providers.provider import ModelConfig, ModelProvider
from providers.sse import ModelChunk

TEST_KEY = "dummy-key"  # 纯假值：仅用于断言脱敏，不是任何真实密钥


class Captured:
    """收集假 upstream 收到的请求（body/headers）。"""

    def __init__(self) -> None:
        self.bodies: list[dict[str, Any]] = []
        self.headers: list[dict[str, str]] = []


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


def fake_upstream(
    captured: Captured,
    chunks: Sequence[str],
    *,
    reject_tools: bool = False,
    reject_status: int = 400,
) -> Starlette:
    """进程内 SSE 假 upstream：默认 200 流式；``reject_tools`` 时带工具就报错。"""

    async def endpoint(request: Request) -> Response:
        body = await request.json()
        captured.bodies.append(body)
        captured.headers.append(dict(request.headers))
        if reject_tools and "tools" in body:
            return JSONResponse(
                {"error": {"message": "tools are not supported by this model"}},
                status_code=reject_status,
            )

        async def generate() -> AsyncIterator[str]:
            for chunk in chunks:
                yield chunk

        return StreamingResponse(generate(), media_type="text/event-stream")

    return Starlette(routes=[Route("/v1/chat/completions", endpoint, methods=["POST"])])


def transport(app: Starlette) -> httpx2.ASGITransport:
    return httpx2.ASGITransport(app=app)


def config(**overrides: Any) -> ModelConfig:
    values: dict[str, Any] = {
        "base_url": "http://fake-upstream/v1",
        "model": "fake-model",
        "api_key": TEST_KEY,
        "timeout_s": 5.0,
    }
    values.update(overrides)
    return ModelConfig(**values)


async def collect(
    provider: ModelProvider,
    *,
    tools: Sequence[dict[str, Any]] | None = None,
) -> list[ModelChunk]:
    try:
        return [
            chunk
            async for chunk in provider.stream([{"role": "user", "content": "你好"}], tools=tools)
        ]
    finally:
        await provider.aclose()
