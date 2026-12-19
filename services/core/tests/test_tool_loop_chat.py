"""Agent 工具循环 chat 集成：tool_calls → 执行 → 结果回填 → 最终回复；tool.status/done/debug。"""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

from agent.tools import MemoryToolbox
from memory.db import Database
from memory.retrieval import MemoryRetriever
from memory.store import MemoryRecord, MemoryStore
from providers.sse import ModelChunk, ToolCall
from session.chat import ChatRuntime
from session.debug_trace import DebugTraceStore
from tests import support_chat


class _ToolProvider:
    def __init__(self, arguments: str, final_text: str = "你喜欢乌龙茶呀。") -> None:
        self.arguments = arguments
        self.final_text = final_text
        self.calls: list[list[dict[str, object]]] = []
        self.tools_seen: list[list[dict[str, Any]] | None] = []
        self.last_degraded = False

    async def stream(
        self,
        messages: list[dict[str, object]],
        tools: list[dict[str, object]] | None = None,
        params: dict[str, object] | None = None,
    ) -> AsyncIterator[ModelChunk]:
        self.calls.append([dict(message) for message in messages])
        self.tools_seen.append(tools)
        if len(self.calls) == 1:
            yield ModelChunk(
                tool_calls=(ToolCall(id="call-1", name="memory_search", arguments=self.arguments),)
            )
            return
        yield ModelChunk(text=self.final_text)

    async def aclose(self) -> None:
        return None


def _runtime(
    tmp_path: Path, provider: _ToolProvider
) -> tuple[ChatRuntime, MemoryStore, DebugTraceStore]:
    store = MemoryStore(Database(tmp_path / "memory.db"))
    store.add(
        MemoryRecord(
            id="mem-tea",
            session_id="char-001",
            content="我最喜欢喝乌龙茶",
            type="fact",
            source_tag="remembered_fact",
            created_at="2026-12-19T10:00:00+00:00",
            importance=0.8,
        )
    )
    service = support_chat.make_settings(tmp_path)
    service.patch({"tools_enabled": True, "debug_enabled": True})
    debug = DebugTraceStore()
    runtime = ChatRuntime(
        service,
        provider_factory=lambda _config: provider,
        retriever=MemoryRetriever(store),
        tools=MemoryToolbox(store),
        debug=debug,
    )
    return runtime, store, debug


def _read_turn(ws: Any) -> tuple[list[dict[str, Any]], list[str]]:
    frames: list[dict[str, Any]] = []
    deltas: list[str] = []
    while True:
        message = ws.receive_json()
        frames.append(message)
        if message["type"] == "chat.delta":
            deltas.append(message["payload"]["text"])
        if message["type"] == "chat.done":
            return frames, deltas


def test_tool_loop_roundtrip_through_chat_ws(tmp_path: Path) -> None:
    provider = _ToolProvider(
        json.dumps({"query": "我最喜欢喝什么茶", "topK": 3}, ensure_ascii=False)
    )
    runtime, store, debug = _runtime(tmp_path, provider)

    with (
        support_chat.app_for(runtime) as client,
        client.websocket_connect("/ws") as ws,
    ):
        support_chat.open_session(ws)
        support_chat.send_chat(ws, "帮我查一下我最喜欢喝什么茶")
        frames, deltas = _read_turn(ws)

    statuses = [
        (frame["payload"]["tool"], frame["payload"]["state"])
        for frame in frames
        if frame["type"] == "tool.status"
    ]
    assert statuses == [("memory.search", "running"), ("memory.search", "succeeded")]
    done = frames[-1]
    assert done["type"] == "chat.done"
    assert "".join(deltas) == "你喜欢乌龙茶呀。"
    assert done["payload"]["toolCalls"][0]["name"] == "memory.search"
    assert "乌龙茶" in done["payload"]["toolCalls"][0]["result"]

    assert len(provider.calls) == 2
    names = [tool["function"]["name"] for tool in provider.tools_seen[0] or []]
    assert names == [
        "memory_search",
        "memory_search_transcript",
        "memory_write",
        "memory_reconstruct",
    ]
    tool_messages = [m for m in provider.calls[1] if m.get("role") == "tool"]
    assert len(tool_messages) == 1
    assert tool_messages[0]["tool_call_id"] == "call-1"
    assert "我最喜欢喝乌龙茶" in str(tool_messages[0]["content"])
    assert store.get("mem-tea").recall_count == 1  # type: ignore[union-attr]
    trace = debug.recent()[0]
    assert trace["toolCalls"][0]["name"] == "memory.search"


def test_tool_failure_sends_failed_status_and_chat_still_succeeds(tmp_path: Path) -> None:
    provider = _ToolProvider("{}", final_text="抱歉，刚才没查到。")
    runtime, _store, _debug = _runtime(tmp_path, provider)

    with (
        support_chat.app_for(runtime) as client,
        client.websocket_connect("/ws") as ws,
    ):
        support_chat.open_session(ws)
        support_chat.send_chat(ws, "帮我查一下")
        frames, deltas = _read_turn(ws)

    statuses = [frame["payload"]["state"] for frame in frames if frame["type"] == "tool.status"]
    assert statuses == ["running", "failed"]
    assert "".join(deltas) == "抱歉，刚才没查到。"
    done = frames[-1]
    assert done["type"] == "chat.done"
    assert done["payload"]["toolCalls"]
    assert "执行失败" in done["payload"]["toolCalls"][0]["result"]
