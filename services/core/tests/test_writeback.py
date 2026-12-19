"""T4-7 异步写回测试：不阻塞回复、失败隔离、日志不含正文、关停清空、聊天路径集成。

运行（在 services/core 下）::

    uv run pytest -q tests/test_writeback.py
"""

from __future__ import annotations

import asyncio
import logging
import sqlite3
import time
from pathlib import Path
from typing import cast

import httpx2
import pytest

from memory.db import Database
from memory.store import MemoryRecord, MemoryStore
from memory.writeback import MemoryWriteback
from providers.provider import ModelConfig, ModelProvider
from session.chat import ChatRuntime
from tests import support_chat


def _record(memory_id: str = "mem-1", content: str = "她说下周三要去面试") -> MemoryRecord:
    return MemoryRecord(
        id=memory_id,
        session_id="char-001",
        content=content,
        type="smalltalk",
        source_tag="remembered_fact",
        created_at="2026-12-10T10:00:00+00:00",
        importance=0.3,
    )


# ---------------------------------------------------------------------------
# 不阻塞 / 失败隔离 / 关停
# ---------------------------------------------------------------------------


def test_submit_does_not_block_and_writes_later() -> None:
    class SlowStore:
        def __init__(self) -> None:
            self.records: list[MemoryRecord] = []

        def add(self, record: MemoryRecord) -> str:
            time.sleep(0.15)  # 模拟慢写库
            self.records.append(record)
            return record.id

    async def scenario() -> None:
        store = SlowStore()
        writeback = MemoryWriteback(cast(MemoryStore, store))
        record = _record("mem-slow")

        started = time.perf_counter()
        writeback.submit(record)
        submit_elapsed = time.perf_counter() - started

        assert submit_elapsed < 0.05, "submit 不应同步写库"
        assert writeback.pending == 1  # worker 还没开始处理
        await writeback.drain()
        assert store.records == [record]
        assert writeback.written == 1
        await writeback.aclose()

    asyncio.run(scenario())


def test_failure_is_logged_without_content(caplog: pytest.LogCaptureFixture) -> None:
    class FailingStore:
        def add(self, record: MemoryRecord) -> str:
            raise RuntimeError("boom")

    caplog.set_level(logging.DEBUG)

    async def scenario() -> None:
        writeback = MemoryWriteback(
            cast(MemoryStore, FailingStore()), max_attempts=3, retry_delay_s=0.001
        )
        writeback.submit(_record(content="用户说了一个秘密"))
        await writeback.drain()
        assert writeback.failed == 1
        await writeback.aclose()

    asyncio.run(scenario())

    assert "秘密" not in caplog.text


def test_worker_continues_after_failure() -> None:
    class FlakyStore:
        def __init__(self) -> None:
            self.calls = 0
            self.records: list[MemoryRecord] = []

        def add(self, record: MemoryRecord) -> str:
            self.calls += 1
            if record.id == "mem-1":
                raise RuntimeError("first fails")
            self.records.append(record)
            return record.id

    async def scenario() -> None:
        store = FlakyStore()
        writeback = MemoryWriteback(cast(MemoryStore, store), retry_delay_s=0.001)
        writeback.submit(_record("mem-1"))
        writeback.submit(_record("mem-2"))
        await writeback.drain()

        assert writeback.failed == 1
        assert writeback.written == 1
        assert [record.id for record in store.records] == ["mem-2"]
        await writeback.aclose()

    asyncio.run(scenario())


def test_transient_failure_is_retried_until_success() -> None:
    class OnceFailingStore:
        def __init__(self) -> None:
            self.calls = 0

        def add(self, record: MemoryRecord) -> str:
            self.calls += 1
            if self.calls == 1:
                raise RuntimeError("temporary")
            return record.id

    async def scenario() -> None:
        store = OnceFailingStore()
        writeback = MemoryWriteback(cast(MemoryStore, store), retry_delay_s=0.001)
        writeback.submit(_record("mem-retry"))
        await writeback.drain()
        assert writeback.failed == 0
        assert writeback.written == 1
        assert store.calls == 2
        await writeback.aclose()

    asyncio.run(scenario())


def test_duplicate_submit_is_deduplicated(tmp_path: Path) -> None:
    store = MemoryStore(Database(tmp_path / "memories.db"))

    async def scenario() -> None:
        writeback = MemoryWriteback(store)
        writeback.submit(_record("mem-a", content="我最喜欢喝乌龙茶"))
        writeback.submit(_record("mem-b", content=" 我最喜欢喝乌龙茶 "))
        await writeback.drain()
        assert writeback.written == 1
        assert writeback.deduplicated == 1
        await writeback.aclose()

    asyncio.run(scenario())
    recent = store.recent("char-001")
    assert [record.id for record in recent] == ["mem-a"]


def test_aclose_flushes_pending_and_drops_later_submits(tmp_path: Path) -> None:
    store = MemoryStore(Database(tmp_path / "memories.db"))
    writeback = MemoryWriteback(store)

    async def scenario() -> None:
        writeback.submit(_record("mem-a", content="我叫小林"))
        writeback.submit(_record("mem-b", content="我最喜欢喝乌龙茶"))
        await writeback.aclose()

        assert store.get("mem-a") is not None
        assert store.get("mem-b") is not None

        writeback.submit(_record("mem-c"))
        assert writeback.pending == 0
        assert store.get("mem-c") is None

    asyncio.run(scenario())


def test_invalid_type_or_source_tag_is_rejected_by_record_contract() -> None:
    """写回只接受白名单 type/sourceTag（由 MemoryRecord 统一校验，不重复实现）。"""
    with pytest.raises(ValueError):
        MemoryRecord(
            id="mem-bad",
            session_id="char-001",
            content="原文",
            type="diary",
            source_tag="remembered_fact",
            created_at="2026-12-10T10:00:00+00:00",
        )
    with pytest.raises(ValueError):
        MemoryRecord(
            id="mem-bad",
            session_id="char-001",
            content="原文",
            type="smalltalk",
            source_tag="made_up",
            created_at="2026-12-10T10:00:00+00:00",
        )


# ---------------------------------------------------------------------------
# 聊天路径集成：chat.done 之后异步写回用户原文
# ---------------------------------------------------------------------------


def _wait_for_recent(
    store: MemoryStore, session_id: str, timeout: float = 2.0
) -> MemoryRecord | None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            recent = store.recent(session_id)
        except sqlite3.OperationalError:  # 与后台写线程偶发竞争
            recent = []
        if recent:
            return recent[0]
        time.sleep(0.01)
    return None


def test_chat_turn_writes_memory_after_done(tmp_path: Path) -> None:
    upstream_app = support_chat.upstream(
        support_chat.sse([support_chat.delta(content="我在"), support_chat.finish("stop")])
    )
    store = MemoryStore(Database(tmp_path / "memories.db"))
    writeback = MemoryWriteback(store)
    service = support_chat.make_settings(tmp_path)

    def factory(config: ModelConfig) -> ModelProvider:
        return ModelProvider(config, transport=httpx2.ASGITransport(app=upstream_app))

    runtime = ChatRuntime(service, provider_factory=factory, writeback=writeback)

    with (
        support_chat.app_for(runtime) as client,
        client.websocket_connect("/ws") as ws,
    ):
        support_chat.open_session(ws)
        support_chat.send_chat(ws, "我叫小林")
        deltas, done = support_chat.drain_chat(ws)
        assert "".join(deltas) == "我在"
        assert done["finishReason"] == "stop"

        record = _wait_for_recent(store, "char-001")

    assert record is not None
    assert record.content == "我叫小林"
    assert record.session_id == "char-001"
    assert record.source_tag == "remembered_fact"


def test_chat_greeting_is_not_written_to_memory(tmp_path: Path) -> None:
    upstream_app = support_chat.upstream(
        support_chat.sse([support_chat.delta(content="你好呀"), support_chat.finish("stop")])
    )
    store = MemoryStore(Database(tmp_path / "memories.db"))
    writeback = MemoryWriteback(store)
    service = support_chat.make_settings(tmp_path)

    def factory(config: ModelConfig) -> ModelProvider:
        return ModelProvider(config, transport=httpx2.ASGITransport(app=upstream_app))

    runtime = ChatRuntime(service, provider_factory=factory, writeback=writeback)

    with (
        support_chat.app_for(runtime) as client,
        client.websocket_connect("/ws") as ws,
    ):
        support_chat.open_session(ws)
        support_chat.send_chat(ws, "你好")
        support_chat.drain_chat(ws)
        record = _wait_for_recent(store, "char-001", timeout=0.3)

    assert record is None
    assert store.recent("char-001") == []


def test_chat_turn_memory_type_and_importance_follow_intent(tmp_path: Path) -> None:
    upstream_app = support_chat.upstream(
        support_chat.sse([support_chat.delta(content="记住啦"), support_chat.finish("stop")])
    )
    store = MemoryStore(Database(tmp_path / "memories.db"))
    writeback = MemoryWriteback(store)
    service = support_chat.make_settings(tmp_path)

    def factory(config: ModelConfig) -> ModelProvider:
        return ModelProvider(config, transport=httpx2.ASGITransport(app=upstream_app))

    runtime = ChatRuntime(service, provider_factory=factory, writeback=writeback)

    with (
        support_chat.app_for(runtime) as client,
        client.websocket_connect("/ws") as ws,
    ):
        support_chat.open_session(ws)
        support_chat.send_chat(ws, "我最喜欢喝乌龙茶")
        support_chat.drain_chat(ws)
        record = _wait_for_recent(store, "char-001")

    assert record is not None
    assert record.content == "我最喜欢喝乌龙茶"
    assert record.type == "fact"
    assert record.importance >= 0.6
