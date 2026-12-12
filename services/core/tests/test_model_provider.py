"""T2-1 ModelProvider 测试：假 upstream（进程内 ASGI）验证流式拼接、工具聚合、
纯文本降级、超时/错误可读、密钥不外泄，以及工具循环最多 3 轮。

覆盖调度追加要求：keep-alive 注释行、reasoning 与 content 分离、``[DONE]``、
tool_calls 的 arguments 是 JSON 字符串、content=null、key 空/非空两条路径、
连接拒绝/404/超时三种可读错误、base_url 的 /v1 拼接。

运行（在 services/core 下）::

    uv run pytest -q tests/test_model_provider.py
"""

from __future__ import annotations

import asyncio
import json
import socket
from collections.abc import AsyncIterator, Mapping, Sequence
from typing import Any

import httpx2
import pytest
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse, Response, StreamingResponse
from starlette.routing import Route

from providers.errors import (
    CONNECT_FAILED_MESSAGE,
    MISSING_BASE_URL_MESSAGE,
    MISSING_MODEL_MESSAGE,
    TIMEOUT_MESSAGE,
    ModelError,
    redact_secret,
)
from providers.provider import DEFAULT_MAX_TOKENS, ModelConfig, ModelProvider
from providers.sse import ModelChunk, ToolCall
from providers.tools import MAX_TOOL_ROUNDS, converse

TEST_KEY = "dummy-key"  # 纯假值：仅用于断言脱敏，不是任何真实密钥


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


class _Captured:
    """收集假 upstream 收到的请求（body/headers）。"""

    def __init__(self) -> None:
        self.bodies: list[dict[str, Any]] = []
        self.headers: list[dict[str, str]] = []


def _fake_upstream(
    captured: _Captured,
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


def _transport(app: Starlette) -> httpx2.ASGITransport:
    return httpx2.ASGITransport(app=app)


def _config(**overrides: Any) -> ModelConfig:
    values: dict[str, Any] = {
        "base_url": "http://fake-upstream/v1",
        "model": "fake-model",
        "api_key": TEST_KEY,
        "timeout_s": 5.0,
    }
    values.update(overrides)
    return ModelConfig(**values)


async def _collect(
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


# ---------------------------------------------------------------------------
# 流式拼接
# ---------------------------------------------------------------------------


def test_stream_concatenates_sse_deltas_without_leaking_key() -> None:
    captured = _Captured()
    chunks = _sse(
        [
            # 真实端点开头会先发 SSE 注释行（keep-alive），解析时必须跳过。
            ": keep-alive",
            _delta(reasoning_content="（先思考）"),
            _delta(content="你"),
            _delta(content="好呀"),
            _delta(reasoning_content="（思考中）"),
            {"choices": [{"delta": {}, "finish_reason": "stop"}]},
        ]
    )
    provider = ModelProvider(_config(), transport=_transport(_fake_upstream(captured, chunks)))

    received = asyncio.run(_collect(provider))

    # 正文只来自 content；reasoning 单独透传，不混进聊天文本。
    assert "".join(chunk.text for chunk in received) == "你好呀"
    assert [chunk.reasoning for chunk in received if chunk.reasoning] == [
        "（先思考）",
        "（思考中）",
    ]
    request_body = captured.bodies[0]
    assert request_body["model"] == "fake-model"
    assert request_body["stream"] is True
    assert request_body["messages"][0]["content"] == "你好"
    assert request_body["max_tokens"] == DEFAULT_MAX_TOKENS
    assert "tools" not in request_body
    assert captured.headers[0]["authorization"] == f"Bearer {TEST_KEY}"
    # 纯文本流的 finish_reason 也要下发（chat.done.finishReason 依赖它）。
    assert [chunk.finish_reason for chunk in received if chunk.finish_reason] == ["stop"]


def test_stream_omits_authorization_header_without_api_key() -> None:
    """空 key 是主验收路径：本地 http 地址 + 无 Authorization 头也能流式回复。"""
    captured = _Captured()
    provider = ModelProvider(
        _config(base_url="http://127.0.0.1:8080/v1", api_key=""),
        transport=_transport(_fake_upstream(captured, _sse([_delta(content="好")]))),
    )

    received = asyncio.run(_collect(provider))

    assert "".join(chunk.text for chunk in received) == "好"
    assert "authorization" not in captured.headers[0]
    # 非空 key 路径由上一个用例断言；这里确认不打 Authorization 也不会报错。
    assert captured.bodies[0]["model"] == "fake-model"


# ---------------------------------------------------------------------------
# 工具调用聚合
# ---------------------------------------------------------------------------


def test_stream_aggregates_tool_call_fragments() -> None:
    captured = _Captured()
    chunks = _sse(
        [
            _delta(
                content=None,
                tool_calls=[
                    {
                        "index": 0,
                        "id": "call_1",
                        "type": "function",
                        "function": {"name": "memory.search", "arguments": '{"q'},
                    }
                ],
            ),
            _delta(tool_calls=[{"index": 0, "function": {"arguments": 'uery": "面试"}'}}]),
            {"choices": [{"delta": {}, "finish_reason": "tool_calls"}]},
        ]
    )
    provider = ModelProvider(_config(), transport=_transport(_fake_upstream(captured, chunks)))

    received = asyncio.run(_collect(provider, tools=[{"type": "function"}]))

    # 有 tool_calls 时 content 是 null：不能当空字符串误判、也不能丢结构。
    assert "".join(chunk.text for chunk in received) == ""
    tool_chunks = [chunk for chunk in received if chunk.tool_calls]
    assert len(tool_chunks) == 1
    call = tool_chunks[0].tool_calls[0]
    assert call.name == "memory.search"
    # arguments 是 JSON 字符串，业务侧需要二次解析。
    assert call.arguments == '{"query": "面试"}'
    assert call.arguments_json() == {"query": "面试"}
    assert call.id == "call_1"
    assert tool_chunks[0].finish_reason == "tool_calls"
    assert captured.bodies[0]["tools"] == [{"type": "function"}]


def test_tool_arguments_invalid_json_returns_empty_dict() -> None:
    call = ToolCall(id="c1", name="memory.write", arguments="not-json")
    assert call.arguments_json() == {}


def test_usage_only_chunk_is_tolerated() -> None:
    """开启 include_usage 后末尾会有只有 usage、没有 choices 的 chunk。"""
    captured = _Captured()
    chunks = _sse(
        [
            _delta(content="好"),
            {"choices": [], "usage": {"prompt_tokens": 3, "completion_tokens": 1}},
        ]
    )
    provider = ModelProvider(
        _config(include_usage=True),
        transport=_transport(_fake_upstream(captured, chunks)),
    )

    received = asyncio.run(_collect(provider))

    assert "".join(chunk.text for chunk in received) == "好"
    assert captured.bodies[0]["stream_options"] == {"include_usage": True}


# ---------------------------------------------------------------------------
# 无工具降级
# ---------------------------------------------------------------------------


def test_tools_unsupported_falls_back_to_plain_text() -> None:
    captured = _Captured()
    app = _fake_upstream(
        captured,
        _sse([_delta(content="纯文本也能聊")]),
        reject_tools=True,
    )
    provider = ModelProvider(_config(), transport=_transport(app))

    received = asyncio.run(_collect(provider, tools=[{"type": "function"}]))

    assert "".join(chunk.text for chunk in received) == "纯文本也能聊"
    assert provider.last_degraded is True
    assert len(captured.bodies) == 2
    assert "tools" in captured.bodies[0]
    assert "tools" not in captured.bodies[1]


def test_http_404_rejecting_tools_is_classified_as_tools_unsupported() -> None:
    """上游用 404 拒绝工具时不能误报成「模型名不存在」，必须走纯文本降级。"""
    captured = _Captured()
    app = _fake_upstream(
        captured,
        _sse([_delta(content="纯文本降级")]),
        reject_tools=True,
        reject_status=404,
    )
    provider = ModelProvider(_config(), transport=_transport(app))

    received = asyncio.run(_collect(provider, tools=[{"type": "function"}]))

    assert "".join(chunk.text for chunk in received) == "纯文本降级"
    assert provider.last_degraded is True
    assert len(captured.bodies) == 2
    assert "tools" in captured.bodies[0]
    assert "tools" not in captured.bodies[1]


def test_tools_disabled_by_settings_never_sent() -> None:
    captured = _Captured()
    provider = ModelProvider(
        _config(tools_enabled=False),
        transport=_transport(_fake_upstream(captured, _sse([_delta(content="好")]))),
    )

    received = asyncio.run(_collect(provider, tools=[{"type": "function"}]))

    assert "".join(chunk.text for chunk in received) == "好"
    assert "tools" not in captured.bodies[0]
    assert provider.last_degraded is False


# ---------------------------------------------------------------------------
# 超时与错误可读
# ---------------------------------------------------------------------------


def test_connection_error_maps_to_user_readable_message() -> None:
    def handler(request: httpx2.Request) -> httpx2.Response:
        raise httpx2.ConnectError("connection refused", request=request)

    provider = ModelProvider(_config(), transport=httpx2.MockTransport(handler))

    with pytest.raises(ModelError) as exc_info:
        asyncio.run(_collect(provider))

    assert str(exc_info.value) == CONNECT_FAILED_MESSAGE
    assert exc_info.value.retryable is True


def test_timeout_raises_readable_retryable_error() -> None:
    def handler(request: httpx2.Request) -> httpx2.Response:
        raise httpx2.ReadTimeout("upstream timed out", request=request)

    provider = ModelProvider(_config(), transport=httpx2.MockTransport(handler))

    with pytest.raises(ModelError) as exc_info:
        asyncio.run(_collect(provider))

    assert str(exc_info.value) == TIMEOUT_MESSAGE
    assert exc_info.value.retryable is True


def _closed_local_port() -> int:
    """拿一个刚关闭的本地端口，保证连接被拒绝。"""
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])
    finally:
        sock.close()


def test_real_local_connection_refused_is_readable() -> None:
    """真实本地地址（端口未开）→ 可读中文提示，而不是把栈抛给用户。"""
    port = _closed_local_port()
    provider = ModelProvider(
        _config(base_url=f"http://127.0.0.1:{port}/v1", timeout_s=2.0),
    )

    with pytest.raises(ModelError) as exc_info:
        asyncio.run(_collect(provider))

    assert str(exc_info.value) == CONNECT_FAILED_MESSAGE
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

    provider = ModelProvider(_config(), transport=httpx2.MockTransport(handler))

    with pytest.raises(ModelError) as exc_info:
        asyncio.run(_collect(provider))

    message = str(exc_info.value)
    assert "鉴权" in message
    assert TEST_KEY not in message
    assert exc_info.value.retryable is False


def test_http_error_is_readable_for_model_misconfiguration() -> None:
    def handler(request: httpx2.Request) -> httpx2.Response:
        return httpx2.Response(404, json={"error": {"message": "not found"}}, request=request)

    provider = ModelProvider(
        _config(model="missing-model"),
        transport=httpx2.MockTransport(handler),
    )

    with pytest.raises(ModelError) as exc_info:
        asyncio.run(_collect(provider))

    message = str(exc_info.value)
    assert "missing-model" in message
    assert "不存在" in message
    assert exc_info.value.status_code == 404
    assert exc_info.value.retryable is False


def test_redact_secret_keeps_empty_secret() -> None:
    assert redact_secret("abc", "") == "abc"
    assert redact_secret(f"key={TEST_KEY}", TEST_KEY) == "key=***"


def test_base_url_join_handles_v1_and_full_suffix() -> None:
    assert (
        _config(base_url="http://127.0.0.1:8080/v1").completions_url()
        == "http://127.0.0.1:8080/v1/chat/completions"
    )
    assert (
        _config(base_url="http://127.0.0.1:8080").completions_url()
        == "http://127.0.0.1:8080/chat/completions"
    )
    full = "http://127.0.0.1:8080/v1/chat/completions"
    assert _config(base_url=full).completions_url() == full


def test_config_from_mapping_reads_settings_and_allows_empty_key() -> None:
    config = ModelConfig.from_mapping(
        {
            "base_url": "http://127.0.0.1:8080/v1",
            "model": "local-model",
            "api_key": "",
            "tools_enabled": "on",
            "timeout_s": "12",
            "max_tokens": "768",
        }
    )

    assert config.base_url == "http://127.0.0.1:8080/v1"
    assert config.model == "local-model"
    assert config.api_key == ""
    assert config.tools_enabled is True
    assert config.timeout_s == 12.0
    assert config.max_tokens == 768


def test_config_from_mapping_missing_fields_has_readable_message() -> None:
    with pytest.raises(ValueError) as exc_info:
        ModelConfig.from_mapping({"model": "m"})
    assert str(exc_info.value) == MISSING_BASE_URL_MESSAGE

    with pytest.raises(ValueError) as exc_info:
        ModelConfig.from_mapping({"base_url": "http://127.0.0.1:1/v1"})
    assert str(exc_info.value) == MISSING_MODEL_MESSAGE


def test_max_tokens_can_be_omitted() -> None:
    captured = _Captured()
    provider = ModelProvider(
        _config(max_tokens=0),
        transport=_transport(_fake_upstream(captured, _sse([_delta(content="好")]))),
    )

    asyncio.run(_collect(provider))

    assert "max_tokens" not in captured.bodies[0]


# ---------------------------------------------------------------------------
# 工具循环
# ---------------------------------------------------------------------------


class _ToolLoopProvider:
    """每轮都要求调用工具；最后一次（不带工具）返回收尾文本。"""

    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []
        self.last_degraded = False

    async def stream(
        self,
        messages: Sequence[Mapping[str, Any]],
        tools: Sequence[Mapping[str, Any]] | None = None,
        params: Mapping[str, Any] | None = None,
    ) -> AsyncIterator[ModelChunk]:
        self.calls.append({"tools": tools, "messages": [dict(m) for m in messages]})
        if tools:
            yield ModelChunk(
                tool_calls=(ToolCall(id="call_1", name="memory.search", arguments="{}"),),
                finish_reason="tool_calls",
            )
        else:
            yield ModelChunk(text="收尾回答")


def test_converse_stops_after_max_tool_rounds() -> None:
    provider = _ToolLoopProvider()
    executions: list[str] = []

    async def execute(name: str, arguments: str) -> str:
        executions.append(name)
        return "命中 1 条记忆"

    result = asyncio.run(
        converse(
            provider,
            [{"role": "user", "content": "找找看"}],
            [{"type": "function"}],
            execute,
        )
    )

    assert executions == ["memory.search"] * MAX_TOOL_ROUNDS
    assert len(provider.calls) == MAX_TOOL_ROUNDS + 1
    assert provider.calls[-1]["tools"] is None
    assert result.text == "收尾回答"
    assert len(result.tool_calls) == MAX_TOOL_ROUNDS
    # 工具结果作为 tool 消息回填给了下一轮模型请求。
    assert any(message.get("role") == "tool" for message in provider.calls[1]["messages"])


def test_converse_returns_direct_text_without_tools() -> None:
    class _PlainProvider:
        last_degraded = False

        async def stream(
            self,
            messages: Sequence[Mapping[str, Any]],
            tools: Sequence[Mapping[str, Any]] | None = None,
            params: Mapping[str, Any] | None = None,
        ) -> AsyncIterator[ModelChunk]:
            yield ModelChunk(text="直接回复")

    async def execute(name: str, arguments: str) -> str:
        raise AssertionError("不应调用工具")

    result = asyncio.run(
        converse(_PlainProvider(), [{"role": "user", "content": "hi"}], None, execute)
    )

    assert result.text == "直接回复"
    assert result.tool_calls == ()
    assert result.degraded is False


def test_converse_isolates_tool_failure() -> None:
    class _OneToolProvider:
        last_degraded = False

        def __init__(self) -> None:
            self.round = 0

        async def stream(
            self,
            messages: Sequence[Mapping[str, Any]],
            tools: Sequence[Mapping[str, Any]] | None = None,
            params: Mapping[str, Any] | None = None,
        ) -> AsyncIterator[ModelChunk]:
            self.round += 1
            if self.round == 1:
                yield ModelChunk(
                    tool_calls=(ToolCall(id="call_x", name="memory.write", arguments="{}"),)
                )
            else:
                yield ModelChunk(text="工具失败也没关系")

    async def execute(name: str, arguments: str) -> str:
        raise RuntimeError("boom with secret-looking payload")

    result = asyncio.run(
        converse(
            _OneToolProvider(),
            [{"role": "user", "content": "记一下"}],
            [{"type": "function"}],
            execute,
        )
    )

    assert result.text == "工具失败也没关系"
    assert len(result.tool_calls) == 1
    assert "失败" in result.tool_calls[0].result
