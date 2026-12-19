"""T4-4 检索桩测试：同 session 召回、跨 session 隔离、k 上限、chat 注入与失败降级。

运行（在 services/core 下）::

    uv run pytest -q tests/test_retrieval.py
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from pathlib import Path
from typing import cast

from memory.db import Database
from memory.retrieval import DEFAULT_INTENT, MemoryRetriever
from memory.store import MemoryRecord, MemoryStore
from providers.provider import ModelConfig
from providers.sse import ModelChunk
from session.chat import ChatRuntime
from tests import support_chat


class _CapturingProvider:
    """记录模型实际收到的 messages，便于断言 L3 注入。"""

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


class _BrokenRetriever:
    def retrieve(
        self,
        query: str,
        session_id: str,
        intent: str | None = None,
        k: int = 5,
    ) -> list[object]:
        raise RuntimeError("retrieval boom")


def _store(tmp_path: Path) -> MemoryStore:
    return MemoryStore(Database(tmp_path / "memories.db"))


def _record(
    memory_id: str,
    content: str,
    *,
    session_id: str = "char-001",
    created_at: str = "2026-12-10T10:00:00+00:00",
) -> MemoryRecord:
    return MemoryRecord(
        id=memory_id,
        session_id=session_id,
        content=content,
        type="fact",
        source_tag="remembered_fact",
        created_at=created_at,
        importance=0.8,
    )


def _chat_runtime(
    tmp_path: Path,
    *,
    provider: _CapturingProvider,
    retriever: MemoryRetriever | None,
) -> ChatRuntime:
    settings = support_chat.make_settings(tmp_path)

    def factory(config: ModelConfig) -> _CapturingProvider:
        return provider

    return ChatRuntime(settings, provider_factory=factory, retriever=retriever)


# ---------------------------------------------------------------------------
# 检索桩本身
# ---------------------------------------------------------------------------


def test_retrieve_recalls_same_session_with_metadata(tmp_path: Path) -> None:
    store = _store(tmp_path)
    store.add(_record("mem-1", "她说下周三要去面试"))
    retriever = MemoryRetriever(store)

    hits = retriever.retrieve("面试", "char-001", DEFAULT_INTENT, k=3)

    assert [candidate.id for candidate in hits] == ["mem-1"]
    candidate = hits[0]
    assert candidate.content == "她说下周三要去面试"
    assert candidate.type == "fact"
    assert candidate.source_tag == "remembered_fact"
    assert candidate.created_at == "2026-12-10T10:00:00+00:00"
    assert candidate.importance == 0.8
    assert candidate.score > 0


def test_retrieve_does_not_cross_sessions(tmp_path: Path) -> None:
    store = _store(tmp_path)
    store.add(_record("mem-other", "她说下周三要去面试", session_id="char-002"))
    retriever = MemoryRetriever(store)

    assert retriever.retrieve("面试", "char-001", DEFAULT_INTENT, k=3) == []


def test_retrieve_respects_k(tmp_path: Path) -> None:
    store = _store(tmp_path)
    store.add(_record("mem-old", "面试要准备", created_at="2026-12-01T10:00:00+00:00"))
    store.add(_record("mem-new", "面试要准备", created_at="2026-12-11T10:00:00+00:00"))
    store.add(_record("mem-mid", "面试要准备", created_at="2026-12-05T10:00:00+00:00"))
    retriever = MemoryRetriever(store)

    hits = retriever.retrieve("面试", "char-001", DEFAULT_INTENT, k=2)

    assert [candidate.id for candidate in hits] == ["mem-new", "mem-mid"]


def test_retrieve_empty_query_returns_empty(tmp_path: Path) -> None:
    store = _store(tmp_path)
    store.add(_record("mem-1", "她说下周三要去面试"))

    assert MemoryRetriever(store).retrieve("   ", "char-001", DEFAULT_INTENT, k=3) == []


# ---------------------------------------------------------------------------
# chat 链路注入（最小 L3）
# ---------------------------------------------------------------------------


def test_chat_injects_retrieved_memory_into_prompt(tmp_path: Path) -> None:
    store = _store(tmp_path)
    store.add(_record("mem-1", "她说下周三要去面试"))
    provider = _CapturingProvider()
    runtime = _chat_runtime(tmp_path, provider=provider, retriever=MemoryRetriever(store))

    with (
        support_chat.app_for(runtime) as client,
        client.websocket_connect("/ws") as ws,
    ):
        support_chat.open_session(ws)
        support_chat.send_chat(ws, "还记得我面试的事吗")
        deltas, done = support_chat.drain_chat(ws)

    assert "".join(deltas) == "好的"
    assert "finishReason" not in done  # 上游没给结束原因时省略
    sent = provider.messages
    assert sent[0]["role"] == "system"
    assert "她说下周三要去面试" in str(sent[0]["content"])
    assert sent[-1] == {"role": "user", "content": "还记得我面试的事吗"}


def test_chat_marks_memory_recalled_and_does_not_repeat_it_next_turn(tmp_path: Path) -> None:
    store = _store(tmp_path)
    store.add(_record("mem-1", "她说下周三要去面试"))
    provider = _CapturingProvider()
    runtime = _chat_runtime(tmp_path, provider=provider, retriever=MemoryRetriever(store))

    with (
        support_chat.app_for(runtime) as client,
        client.websocket_connect("/ws") as ws,
    ):
        support_chat.open_session(ws)
        support_chat.send_chat(ws, "还记得我面试的事吗")
        support_chat.drain_chat(ws)
        assert "她说下周三要去面试" in str(provider.messages)

        support_chat.send_chat(ws, "还记得我面试的事吗")
        support_chat.drain_chat(ws)

    recalled = store.get("mem-1")
    assert recalled is not None
    assert recalled.recall_count == 1
    assert recalled.content == "她说下周三要去面试"
    # 刚回忆过 → 下一轮被压制，不再重复注入。
    assert provider.messages == [{"role": "user", "content": "还记得我面试的事吗"}]


def test_chat_does_not_inject_other_session_memory(tmp_path: Path) -> None:
    store = _store(tmp_path)
    store.add(_record("mem-other", "她说下周三要去面试", session_id="char-002"))
    provider = _CapturingProvider()
    runtime = _chat_runtime(tmp_path, provider=provider, retriever=MemoryRetriever(store))

    with (
        support_chat.app_for(runtime) as client,
        client.websocket_connect("/ws") as ws,
    ):
        support_chat.open_session(ws)
        support_chat.send_chat(ws, "面试")
        support_chat.drain_chat(ws)

    assert provider.messages == [{"role": "user", "content": "面试"}]


def test_retrieval_failure_does_not_break_reply(tmp_path: Path) -> None:
    provider = _CapturingProvider(reply="检索挂了也能聊")
    runtime = _chat_runtime(
        tmp_path,
        provider=provider,
        retriever=cast(MemoryRetriever, _BrokenRetriever()),
    )

    with (
        support_chat.app_for(runtime) as client,
        client.websocket_connect("/ws") as ws,
    ):
        support_chat.open_session(ws)
        support_chat.send_chat(ws, "还记得我面试的事吗")
        deltas, done = support_chat.drain_chat(ws)

    assert "".join(deltas) == "检索挂了也能聊"
    assert done["messageId"]
    assert provider.messages == [{"role": "user", "content": "还记得我面试的事吗"}]
