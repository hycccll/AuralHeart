"""OpenAI 兼容 SSE 解析：``data:`` 行、``[DONE]``、delta 与 tool_calls 分片聚合。

从 ``providers.model`` 拆出（T-S1），只负责「把 SSE 行变成 :class:`ModelChunk`」，
不做 HTTP、不拼请求、不映射错误。``iter_sse_chunks`` 是唯一入口。
"""

from __future__ import annotations

import json
import logging
from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Any

logger = logging.getLogger(__name__)

#: ``data: [DONE]`` 表示本次流结束。
SSE_DONE = "[DONE]"


@dataclass(frozen=True, slots=True)
class ToolCall:
    """模型请求的一次工具调用（``arguments`` 是上游给的 JSON **字符串**）。"""

    id: str
    name: str
    arguments: str

    def arguments_json(self) -> dict[str, Any]:
        """把 arguments 二次解析为 dict；非法 JSON 返回空 dict（不抛给用户）。"""
        try:
            parsed = json.loads(self.arguments) if self.arguments.strip() else {}
        except json.JSONDecodeError:
            logger.warning("工具调用参数不是合法 JSON，按空参数处理 tool=%s", self.name)
            return {}
        return parsed if isinstance(parsed, dict) else {}

    def as_openai_dict(self) -> dict[str, Any]:
        """转成回填 messages 所需的 assistant.tool_calls 元素。"""
        return {
            "id": self.id,
            "type": "function",
            "function": {"name": self.name, "arguments": self.arguments},
        }


@dataclass(frozen=True, slots=True)
class ModelChunk:
    """一条流式增量。

    ``text`` 是可直接推给聊天区的正文；``reasoning`` 是模型推理片段（P0 只透传，
    默认不进聊天区）；``tool_calls`` 只在流的末尾一次性给出。
    """

    text: str = ""
    reasoning: str | None = None
    tool_calls: tuple[ToolCall, ...] = ()
    finish_reason: str | None = None


def sse_data(line: str) -> str | None:
    """从一行 SSE 中取 ``data:`` 负载；注释/空行/其他字段返回 None。"""
    stripped = line.strip()
    if not stripped or stripped.startswith(":"):
        return None
    if not stripped.startswith("data:"):
        return None
    return stripped[len("data:") :].strip()


def has_content(chunk: ModelChunk) -> bool:
    return bool(chunk.text or chunk.reasoning)


def parse_event(
    event: Any,
    tool_buffer: dict[int, dict[str, str]],
    finish_reason: str | None,
) -> tuple[ModelChunk | None, str | None]:
    """解析一条 SSE JSON：返回（可立即下发的增量, 最新 finish_reason）。"""
    if not isinstance(event, dict):
        return None, finish_reason
    choices = event.get("choices")
    if not isinstance(choices, list) or not choices:
        return None, finish_reason
    choice = choices[0]
    if not isinstance(choice, dict):
        return None, finish_reason
    new_finish = choice.get("finish_reason")
    if isinstance(new_finish, str) and new_finish:
        finish_reason = new_finish
    delta = choice.get("delta")
    if not isinstance(delta, dict):
        return None, finish_reason

    for call in _iter_tool_call_deltas(delta):
        _accumulate_tool_call(tool_buffer, call)

    text = delta.get("content")
    reasoning = delta.get("reasoning_content") or delta.get("reasoning")
    return (
        ModelChunk(
            text=text if isinstance(text, str) else "",
            reasoning=reasoning if isinstance(reasoning, str) and reasoning else None,
        ),
        finish_reason,
    )


def _iter_tool_call_deltas(delta: dict[str, Any]) -> list[Any]:
    calls = delta.get("tool_calls")
    return calls if isinstance(calls, list) else []


def _accumulate_tool_call(buffer: dict[int, dict[str, str]], call: Any) -> None:
    """把 OpenAI 流式 tool_calls 分片按 index 合并；容错缺字段的片段。"""
    if not isinstance(call, dict):
        return
    index = call.get("index")
    if not isinstance(index, int):
        index = len(buffer)
    entry = buffer.setdefault(index, {"id": "", "name": "", "arguments": ""})
    call_id = call.get("id")
    if isinstance(call_id, str) and call_id:
        entry["id"] = call_id
    function = call.get("function")
    if isinstance(function, dict):
        name = function.get("name")
        arguments = function.get("arguments")
        if isinstance(name, str):
            entry["name"] += name
        if isinstance(arguments, str):
            entry["arguments"] += arguments


def collect_tool_calls(buffer: dict[int, dict[str, str]]) -> tuple[ToolCall, ...]:
    """把聚合后的分片转成按 index 排序的 :class:`ToolCall` 元组。"""
    return tuple(
        ToolCall(
            id=data["id"] or f"call_{index}",
            name=data["name"],
            arguments=data["arguments"],
        )
        for index, data in sorted(buffer.items())
    )


async def iter_sse_chunks(lines: AsyncIterator[str]) -> AsyncIterator[ModelChunk]:
    """把 SSE 文本行流式转成 :class:`ModelChunk`。

    - 跳过 ``:`` 注释/空行，``data: [DONE]`` 收尾；
    - **只**把 content/reasoning 作为中间增量下发；
    - 流末尾：有 tool_calls 发一帧聚合结果（finish_reason 缺省 ``tool_calls``）；
      纯文本流则补发一帧只带 finish_reason 的增量（chat.done 用）。
    """
    tool_buffer: dict[int, dict[str, str]] = {}
    finish_reason: str | None = None
    async for line in lines:
        data = sse_data(line)
        if data is None:
            continue
        if data == SSE_DONE:
            break
        try:
            event = json.loads(data)
        except json.JSONDecodeError:
            logger.debug("忽略无法解析的 SSE 数据行（非 JSON）")
            continue
        chunk, finish_reason = parse_event(event, tool_buffer, finish_reason)
        if chunk is not None and has_content(chunk):
            yield chunk

    if tool_buffer:
        yield ModelChunk(
            tool_calls=collect_tool_calls(tool_buffer),
            finish_reason=finish_reason or "tool_calls",
        )
    elif finish_reason is not None:
        yield ModelChunk(finish_reason=finish_reason)
