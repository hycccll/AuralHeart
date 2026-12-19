"""记忆工具执行器：白名单 wire 名、参数校验、session 隔离、写去重与重建回填。"""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any, cast

import pytest

from agent.tools import MemoryToolbox, display_tool_name, tool_call_payloads, tool_definitions
from memory.db import Database
from memory.retrieval import MemoryRetriever
from memory.store import MemoryRecord, MemoryStore
from memory.writeback import MemoryWriteback
from providers.sse import ModelChunk
from providers.tools import ToolCallRecord
from session.chat import ChatRuntime
from tests import support_chat


class _FakeProvider:
    def __init__(self) -> None:
        self.calls: list[list[dict[str, object]]] = []

    async def stream(
        self,
        messages: list[dict[str, object]],
        tools: list[dict[str, object]] | None = None,
        params: dict[str, object] | None = None,
    ) -> AsyncIterator[ModelChunk]:
        self.calls.append([dict(message) for message in messages])
        yield ModelChunk(text="我好像记得，下周三要去面试。")

    async def aclose(self) -> None:
        return None


def _record(memory_id: str = "mem-1", *, session_id: str = "char-001") -> MemoryRecord:
    return MemoryRecord(
        id=memory_id,
        session_id=session_id,
        content="她说下周三要去面试",
        type="fact",
        source_tag="remembered_fact",
        created_at="2026-12-10T10:00:00+00:00",
        importance=0.8,
    )


def _runtime(
    tmp_path: Path, *, with_writeback: bool = True
) -> tuple[ChatRuntime, MemoryStore, MemoryWriteback]:
    store = MemoryStore(Database(tmp_path / "memory.db"))
    store.add(_record())
    store.add(_record("mem-other", session_id="char-002"))
    writeback = MemoryWriteback(store)
    runtime = ChatRuntime(
        support_chat.make_settings(tmp_path),
        retriever=MemoryRetriever(store),
        writeback=writeback if with_writeback else None,
    )
    return runtime, store, writeback


def _args(**values: Any) -> str:
    return json.dumps(values, ensure_ascii=False)


def test_tool_definitions_use_wire_names_and_canonical_display() -> None:
    names = [tool["function"]["name"] for tool in tool_definitions()]
    assert set(names) == {
        "memory_search",
        "memory_search_transcript",
        "memory_write",
        "memory_reconstruct",
    }
    assert all("." not in name for name in names)
    assert display_tool_name("memory_search") == "memory.search"
    assert display_tool_name("unknown_tool") == "unknown_tool"
    assert tool_call_payloads([]) == []
    long_result = "资料" * 600
    payload = tool_call_payloads(
        [ToolCallRecord(name="memory_search", arguments="{}", result=long_result)]
    )
    assert payload[0]["name"] == "memory.search"
    assert payload[0]["result"] == long_result  # chat.done 不再截成 240 字摘要


def test_memory_search_only_same_session_and_marks_recalled(tmp_path: Path) -> None:
    runtime, store, _writeback = _runtime(tmp_path)

    async def scenario() -> str:
        toolbox = MemoryToolbox(store)
        return await toolbox.execute(
            "memory_search",
            _args(query="面试", topK=3),
            runtime=runtime,
            provider=cast(Any, None),
            session_id="char-001",
            context_text="",
        )

    result = json.loads(asyncio.run(scenario()))
    assert result["note"].startswith("以下为记忆资料")
    assert [hit["id"] for hit in result["hits"]] == ["mem-1"]
    assert result["hits"][0]["detail"] <= 1.0
    assert store.get("mem-1").recall_count == 1  # type: ignore[union-attr]
    assert store.get("mem-other").recall_count == 0  # type: ignore[union-attr]


def test_memory_write_dedupes_and_validates(tmp_path: Path) -> None:
    runtime, store, _writeback = _runtime(tmp_path)

    async def scenario() -> tuple[dict[str, Any], dict[str, Any]]:
        toolbox = MemoryToolbox(store)
        first = await toolbox.execute(
            "memory_write",
            _args(content="我最喜欢喝乌龙茶", type="fact", importance=0.8),
            runtime=runtime,
            provider=cast(Any, None),
            session_id="char-001",
            context_text="",
        )
        second = await toolbox.execute(
            "memory_write",
            _args(content="我最喜欢喝乌龙茶", type="fact"),
            runtime=runtime,
            provider=cast(Any, None),
            session_id="char-001",
            context_text="",
        )
        return json.loads(first), json.loads(second)

    first, second = asyncio.run(scenario())
    assert first["written"] is True
    assert second == {"written": False, "deduplicated": True, "id": first["id"]}
    assert store.get(first["id"]).content == "我最喜欢喝乌龙茶"  # type: ignore[union-attr]

    async def bad() -> None:
        await MemoryToolbox(store).execute(
            "memory_write",
            _args(content="x", importance=2.0),
            runtime=runtime,
            provider=cast(Any, None),
            session_id="char-001",
            context_text="",
        )

    with pytest.raises(ValueError):
        asyncio.run(bad())


def test_memory_search_bypasses_recent_suppression(tmp_path: Path) -> None:
    runtime, store, _writeback = _runtime(tmp_path)
    retriever = runtime.retriever
    assert isinstance(retriever, MemoryRetriever)
    hits = retriever.retrieve("面试", "char-001", k=3)
    assert [hit.id for hit in hits] == ["mem-1"]
    retriever.mark_injected(["mem-1"])
    assert retriever.retrieve("面试", "char-001", k=3) == []  # 被动注入被压制

    async def scenario() -> dict[str, Any]:
        return json.loads(
            await MemoryToolbox(store).execute(
                "memory_search",
                _args(query="面试", topK=3),
                runtime=runtime,
                provider=cast(Any, None),
                session_id="char-001",
                context_text="",
            )
        )

    result = asyncio.run(scenario())
    assert [hit["id"] for hit in result["hits"]] == ["mem-1"]
    assert store.get("mem-1").recall_count == 2  # type: ignore[union-attr]


def test_memory_reconstruct_tool_appends_refs_record(tmp_path: Path) -> None:
    runtime, store, writeback = _runtime(tmp_path)
    provider = _FakeProvider()

    async def scenario() -> dict[str, Any]:
        toolbox = MemoryToolbox(store)
        text = await toolbox.execute(
            "memory_reconstruct",
            _args(memoryId="mem-1"),
            runtime=runtime,
            provider=provider,
            session_id="char-001",
            context_text="你还记得面试的事吗？",
        )
        await writeback.drain()
        return json.loads(text)

    result = asyncio.run(scenario())
    assert result["text"] == "我好像记得，下周三要去面试。"
    assert 0.0 <= result["qRecon"] <= 1.0
    assert result["sourceTag"] == "reconstructed_detail"
    assert result["refs"] == ["mem-1"]
    assert len(provider.calls) == 1
    reconstructed = store.get(result["memoryId"])
    assert reconstructed is not None
    assert reconstructed.refs == ("mem-1",)
    assert reconstructed.source_tag == "reconstructed_detail"
    assert store.get("mem-1").content == "她说下周三要去面试"  # type: ignore[union-attr]


def test_unknown_tool_and_missing_query_are_rejected(tmp_path: Path) -> None:
    runtime, store, _writeback = _runtime(tmp_path)

    async def bad_name() -> None:
        await MemoryToolbox(store).execute(
            "shell",
            "{}",
            runtime=runtime,
            provider=cast(Any, None),
            session_id="char-001",
            context_text="",
        )

    async def bad_query() -> None:
        await MemoryToolbox(store).execute(
            "memory_search",
            "{}",
            runtime=runtime,
            provider=cast(Any, None),
            session_id="char-001",
            context_text="",
        )

    with pytest.raises(ValueError):
        asyncio.run(bad_name())
    with pytest.raises(ValueError):
        asyncio.run(bad_query())
