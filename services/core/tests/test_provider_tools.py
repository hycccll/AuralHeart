"""T2-1 ModelProvider 工具测试：tool_calls 分片聚合、arguments 二次解析、
上游拒绝工具时降级纯文本、工具开关，以及 ``converse`` 最多 3 轮/失败隔离。

运行（在 services/core 下）::

    uv run pytest -q tests/test_provider_tools.py
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Mapping, Sequence
from typing import Any

from providers.provider import ModelProvider
from providers.sse import ModelChunk, ToolCall
from providers.tools import MAX_TOOL_ROUNDS, converse
from tests.support_provider import Captured, collect, config, delta, fake_upstream, sse, transport


def test_stream_aggregates_tool_call_fragments() -> None:
    captured = Captured()
    chunks = sse(
        [
            delta(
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
            delta(tool_calls=[{"index": 0, "function": {"arguments": 'uery": "面试"}'}}]),
            {"choices": [{"delta": {}, "finish_reason": "tool_calls"}]},
        ]
    )
    provider = ModelProvider(config(), transport=transport(fake_upstream(captured, chunks)))

    received = asyncio.run(collect(provider, tools=[{"type": "function"}]))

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


def test_tools_unsupported_falls_back_to_plain_text() -> None:
    captured = Captured()
    app = fake_upstream(
        captured,
        sse([delta(content="纯文本也能聊")]),
        reject_tools=True,
    )
    provider = ModelProvider(config(), transport=transport(app))

    received = asyncio.run(collect(provider, tools=[{"type": "function"}]))

    assert "".join(chunk.text for chunk in received) == "纯文本也能聊"
    assert provider.last_degraded is True
    assert len(captured.bodies) == 2
    assert "tools" in captured.bodies[0]
    assert "tools" not in captured.bodies[1]


def test_http_404_rejecting_tools_is_classified_as_tools_unsupported() -> None:
    """上游用 404 拒绝工具时不能误报成「模型名不存在」，必须走纯文本降级。"""
    captured = Captured()
    app = fake_upstream(
        captured,
        sse([delta(content="纯文本降级")]),
        reject_tools=True,
        reject_status=404,
    )
    provider = ModelProvider(config(), transport=transport(app))

    received = asyncio.run(collect(provider, tools=[{"type": "function"}]))

    assert "".join(chunk.text for chunk in received) == "纯文本降级"
    assert provider.last_degraded is True
    assert len(captured.bodies) == 2
    assert "tools" in captured.bodies[0]
    assert "tools" not in captured.bodies[1]


def test_tools_disabled_by_settings_never_sent() -> None:
    captured = Captured()
    provider = ModelProvider(
        config(tools_enabled=False),
        transport=transport(fake_upstream(captured, sse([delta(content="好")]))),
    )

    received = asyncio.run(collect(provider, tools=[{"type": "function"}]))

    assert "".join(chunk.text for chunk in received) == "好"
    assert "tools" not in captured.bodies[0]
    assert provider.last_degraded is False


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
