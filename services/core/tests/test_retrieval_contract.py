"""可替换检索契约：只有 retrieve 的最小实现也能注入 create_app 并跑通聊天。"""

from __future__ import annotations

from collections.abc import AsyncIterator, Sequence
from datetime import datetime
from pathlib import Path

from fastapi.testclient import TestClient

from app.main import create_app
from memory.db import Database
from memory.retrieval import MemoryRetriever
from memory.retrieval_contract import (
    Candidate,
    MemoryRetrieverLike,
    SupportsGetRecord,
    SupportsMarkInjected,
    get_record,
    mark_injected,
    retrieve_for_tool,
)
from memory.store import MemoryRecord, MemoryStore
from providers.sse import ModelChunk
from session.chat import ChatRuntime
from session.ws import ServerConfig
from tests import support_chat


class _CapturingProvider:
    def __init__(self, reply: str = "好的") -> None:
        self.reply = reply
        self.messages: list[dict[str, object]] = []

    async def stream(
        self,
        messages: list[dict[str, object]],
        tools: list[dict[str, object]] | None = None,
        params: dict[str, object] | None = None,
    ) -> AsyncIterator[ModelChunk]:
        self.messages = [dict(message) for message in messages]
        yield ModelChunk(text=self.reply)

    async def aclose(self) -> None:
        return None


class _MinimalRetriever:
    """新记忆系统可能只有 retrieve，没有 mark_injected / get_record。"""

    def __init__(self) -> None:
        self.calls: list[tuple[str, str, str | None, int]] = []

    def retrieve(
        self,
        query: str,
        session_id: str,
        intent: str | None = None,
        k: int = 5,
    ) -> Sequence[Candidate]:
        self.calls.append((query, session_id, intent, k))
        return [
            Candidate(
                id="new-mem-1",
                content="新记忆系统说：他喜欢桂花乌龙",
                type="fact",
                source_tag="remembered_fact",
                created_at="2026-12-21T10:00:00+00:00",
                importance=0.8,
                score=0.88,
            )
        ]


class _CapableRetriever:
    def __init__(self) -> None:
        self.marked: list[list[str]] = []
        self.record = MemoryRecord(
            id="cap-1",
            session_id="s1",
            content="可重建的原文",
            type="fact",
            source_tag="remembered_fact",
            created_at="2026-12-21T10:00:00+00:00",
        )

    def retrieve(
        self, query: str, session_id: str, intent: str | None = None, k: int = 5
    ) -> list[Candidate]:
        return []

    def mark_injected(self, memory_ids: Sequence[str], now: datetime | None = None) -> None:
        self.marked.append(list(memory_ids))

    def get_record(self, memory_id: str) -> MemoryRecord | None:
        return self.record if memory_id == self.record.id else None


def test_memory_retriever_is_structurally_compatible() -> None:
    store = MemoryStore(Database(Path(":memory:")))
    assert isinstance(MemoryRetriever(store), MemoryRetrieverLike)
    assert isinstance(MemoryRetriever(store), SupportsMarkInjected)
    assert isinstance(MemoryRetriever(store), SupportsGetRecord)


def test_optional_capability_helpers_skip_when_absent() -> None:
    minimal = _MinimalRetriever()
    mark_injected(minimal, ["x"])
    assert get_record(minimal, "x") is None

    capable = _CapableRetriever()
    mark_injected(capable, ["cap-1"])
    assert capable.marked == [["cap-1"]]
    assert get_record(capable, "cap-1") == capable.record
    assert get_record(capable, "missing") is None
    assert isinstance(capable, SupportsMarkInjected)
    assert isinstance(capable, SupportsGetRecord)
    assert [hit.id for hit in retrieve_for_tool(minimal, "喝什么茶", "s1", k=3)] == ["new-mem-1"]
    assert [hit.id for hit in retrieve_for_tool(capable, "原文", "s1", k=3)] == []


def test_minimal_retriever_can_be_injected_into_create_app_and_chat(tmp_path: Path) -> None:
    settings = support_chat.make_settings(tmp_path)
    provider = _CapturingProvider()
    runtime = ChatRuntime(settings, provider_factory=lambda _config: provider, retriever=None)
    store = MemoryStore(Database(tmp_path / "mem.db"))
    custom = _MinimalRetriever()
    app = create_app(
        config=ServerConfig(chunk_delay_s=0.0, bubble_delay_s=0.0),
        settings_service=settings,
        chat_runtime=runtime,
        memory_store=store,
        retriever=custom,
    )
    assert app.state.chat_runtime.retriever is custom

    with TestClient(app) as client, client.websocket_connect("/ws") as ws:
        support_chat.open_session(ws)
        support_chat.send_chat(ws, "还记得我喜欢喝什么茶吗")
        deltas, done = support_chat.drain_chat(ws)

    assert "".join(deltas) == "好的"
    assert done["messageId"]
    assert custom.calls and custom.calls[0][0] == "还记得我喜欢喝什么茶吗"
    assert custom.calls[0][2] == "偏好"  # classify_intent 对这句的实际标签
    assert any("新记忆系统说：他喜欢桂花乌龙" in str(m.get("content")) for m in provider.messages)


def test_old_retriever_still_default_when_create_app_gets_no_override(tmp_path: Path) -> None:
    settings = support_chat.make_settings(tmp_path)
    runtime = ChatRuntime(
        settings, retriever=MemoryRetriever(MemoryStore(Database(tmp_path / "m.db")))
    )
    app = create_app(
        config=ServerConfig(chunk_delay_s=0.0, bubble_delay_s=0.0),
        settings_service=settings,
        chat_runtime=runtime,
        memory_store=MemoryStore(Database(tmp_path / "m2.db")),
    )
    assert isinstance(app.state.chat_runtime.retriever, MemoryRetriever)
    assert app.state.memory_retriever is runtime.retriever
