"""工具循环（最多 ``MAX_TOOL_ROUNDS`` 轮）：``converse()`` 与相关类型。

从 ``providers.model`` 拆出（T-S1）。本模块只依赖 ``providers.sse`` 的流式增量
与工具调用类型；HTTP/错误映射在 ``providers.errors``，provider 编排在
``providers.model``。
"""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator, Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Protocol

from providers.sse import ModelChunk, ToolCall

logger = logging.getLogger(__name__)

#: 工具循环最多轮数（设计 §3.1：默认 3）。
MAX_TOOL_ROUNDS = 3

Message = dict[str, Any]
ToolDefinition = dict[str, Any]
ToolExecutor = Callable[[str, str], Awaitable[str]]


@dataclass(frozen=True, slots=True)
class ToolCallRecord:
    """一轮工具执行的记录（工具名 + 结果摘要，供 chat.done.toolCalls 用）。"""

    name: str
    arguments: str
    result: str


@dataclass(frozen=True, slots=True)
class ConversationResult:
    """``converse()`` 的结果：最终文本 + 工具执行记录 + 是否发生了降级。"""

    text: str
    tool_calls: tuple[ToolCallRecord, ...]
    degraded: bool


class SupportsStream(Protocol):
    """``converse()`` 依赖的最小接口（便于测试注入假 provider）。"""

    def stream(
        self,
        messages: Sequence[Message],
        tools: Sequence[ToolDefinition] | None = None,
        params: Mapping[str, Any] | None = None,
    ) -> AsyncIterator[ModelChunk]: ...


async def converse(
    provider: SupportsStream,
    messages: Sequence[Message],
    tools: Sequence[ToolDefinition] | None,
    execute_tool: ToolExecutor,
    *,
    max_tool_rounds: int = MAX_TOOL_ROUNDS,
    on_reasoning: Callable[[str], None] | None = None,
) -> ConversationResult:
    """跑完一次「模型 → 工具 → 模型」对话，返回最终文本。

    工具执行异常被隔离：只记录工具名，结果回填可读失败文案，继续生成；最多执行
    ``max_tool_rounds`` 轮，超出则以不带工具的最后一次请求收尾。
    """
    conversation: list[Message] = [dict(message) for message in messages]
    records: list[ToolCallRecord] = []
    degraded = False

    for _round in range(max_tool_rounds):
        text_parts: list[str] = []
        calls: list[ToolCall] = []
        async for chunk in provider.stream(conversation, tools=tools):
            if chunk.reasoning and on_reasoning is not None:
                on_reasoning(chunk.reasoning)
            if chunk.text:
                text_parts.append(chunk.text)
            calls.extend(chunk.tool_calls)
        if getattr(provider, "last_degraded", False):
            degraded = True
        if not calls:
            return ConversationResult(
                text="".join(text_parts),
                tool_calls=tuple(records),
                degraded=degraded,
            )

        assistant_text = "".join(text_parts)
        conversation.append(
            {
                "role": "assistant",
                "content": assistant_text,
                "tool_calls": [call.as_openai_dict() for call in calls],
            }
        )
        for call in calls:
            result = await _execute_tool_safely(execute_tool, call)
            records.append(ToolCallRecord(name=call.name, arguments=call.arguments, result=result))
            conversation.append({"role": "tool", "tool_call_id": call.id, "content": result})

    # 工具轮次用尽：最后一次显式不带工具，强制模型给出文本收尾。
    final_parts: list[str] = []
    async for chunk in provider.stream(conversation, tools=None):
        if chunk.reasoning and on_reasoning is not None:
            on_reasoning(chunk.reasoning)
        if chunk.text:
            final_parts.append(chunk.text)
    if getattr(provider, "last_degraded", False):
        degraded = True
    return ConversationResult(
        text="".join(final_parts),
        tool_calls=tuple(records),
        degraded=degraded,
    )


async def _execute_tool_safely(execute_tool: ToolExecutor, call: ToolCall) -> str:
    """执行单个工具；异常只记录工具名（不含参数，避免密钥/隐私入日志）。"""
    try:
        return await execute_tool(call.name, call.arguments)
    except Exception:
        logger.exception("工具执行失败 tool=%s（已跳过，不中断回复）", call.name)
        return f"工具 {call.name} 执行失败，已跳过"
