"""相处摘要自动触发：指纹、轮次/空闲/启动、退避、与聊天收尾接线。"""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator, Callable
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from fastapi.testclient import TestClient

from app.main import create_app
from context.assembler import ContextAssembler
from memory.consolidation import MemoryConsolidationService
from memory.db import Database
from memory.sessions import ConversationStore
from memory.store import MemoryRecord, MemoryStore
from memory.summary import MemorySummaryStore, SummaryError, evidence_fingerprint
from providers.sse import ModelChunk
from session.chat import ChatRuntime
from session.ws import ServerConfig
from tests import support_chat


def _record(memory_id: str, content: str = "她喜欢乌龙茶") -> MemoryRecord:
    return MemoryRecord(
        id=memory_id,
        session_id="s1",
        content=content,
        type="fact",
        source_tag="remembered_fact",
        created_at="2026-12-20T04:00:00+00:00",
        importance=0.7,
    )


def _valid_json(about: str = "对方喜欢喝乌龙茶。", sources: list[str] | None = None) -> str:
    return json.dumps(
        {
            "about_you": [{"text": about, "sources": sources or ["mem-1"]}],
            "recent": [],
            "preferences": [],
            "open_loops": [],
        },
        ensure_ascii=False,
    )


class _Provider:
    def __init__(self, chunks: list[str] | None = None) -> None:
        self.chunks = chunks or [_valid_json()]
        self.calls = 0

    async def stream(
        self,
        messages: list[dict[str, object]],
        tools: list[dict[str, object]] | None = None,
        params: dict[str, object] | None = None,
    ) -> AsyncIterator[SimpleNamespace]:
        index = min(self.calls, len(self.chunks) - 1)
        self.calls += 1
        yield SimpleNamespace(text=self.chunks[index])

    async def aclose(self) -> None:
        return None


class _Runtime:
    def __init__(self, provider: _Provider) -> None:
        self.provider = provider
        self.settings = SimpleNamespace(model_config=lambda: SimpleNamespace(model="fake-model"))

    def create_provider(self) -> _Provider:
        return self.provider


def _service(
    store: MemoryStore,
    summaries: MemorySummaryStore,
    provider: _Provider,
    **overrides: Any,
) -> MemoryConsolidationService:
    options: dict[str, Any] = {"idle_seconds": 0, "turn_settle_seconds": 0}
    options.update(overrides)
    return MemoryConsolidationService(
        runtime=_Runtime(provider),
        memories=store,
        summaries=summaries,
        **options,
    )


async def _wait_until(predicate: Callable[[], bool], timeout: float = 2.0) -> None:
    deadline = asyncio.get_running_loop().time() + timeout
    while not predicate():
        if asyncio.get_running_loop().time() >= deadline:
            raise AssertionError("等待条件超时")
        await asyncio.sleep(0.01)


def _db(tmp_path: Path) -> tuple[MemoryStore, MemorySummaryStore]:
    database = Database(tmp_path / "auto.db")
    store = MemoryStore(database)
    return store, MemorySummaryStore(database, store)


def test_fingerprint_changes_with_new_or_deleted_evidence(tmp_path: Path) -> None:
    store, summaries = _db(tmp_path)
    store.add(_record("mem-1"))
    records = store.all("s1")
    assert evidence_fingerprint(records) == evidence_fingerprint(records)
    summaries.add("s1", {}, model="m", evidence_hash=evidence_fingerprint(records))
    provider = _Provider()
    service = _service(store, summaries, provider, every_turns=99)
    assert not service.needs_consolidation("s1")
    store.add(_record("mem-2", "下周三面试"))
    assert service.needs_consolidation("s1")
    store.delete("mem-1")
    assert service.needs_consolidation("s1")


def test_every_n_turns_triggers_once_and_skips_without_new_evidence(tmp_path: Path) -> None:
    async def scenario() -> None:
        store, summaries = _db(tmp_path)
        store.add(_record("mem-1"))
        provider = _Provider()
        service = _service(store, summaries, provider, every_turns=2)

        service.notify_turn("s1")
        await asyncio.sleep(0.05)
        assert provider.calls == 0
        assert summaries.latest("s1") is None

        service.notify_turn("s1")
        await _wait_until(lambda: summaries.latest("s1") is not None)
        latest = summaries.latest("s1")
        assert latest is not None
        assert latest.trigger == "auto_turns"
        assert latest.evidence_hash == evidence_fingerprint(store.all("s1"))
        assert provider.calls == 1
        status = service.status("s1")
        assert status["needsConsolidation"] is False
        assert status["running"] is False
        assert status["lastTrigger"] == "auto_turns"

        # 再两轮但没有新证据：不调用模型，不产生新版本。
        service.notify_turn("s1")
        service.notify_turn("s1")
        await asyncio.sleep(0.05)
        assert provider.calls == 1
        assert summaries.version_count("s1") == 1

        # 新证据出现；再两轮触发第二版。
        store.add(_record("mem-2", "下周三面试"))
        assert service.status("s1")["needsConsolidation"] is True
        service.notify_turn("s1")
        service.notify_turn("s1")
        await _wait_until(lambda: summaries.version_count("s1") == 2)
        assert provider.calls == 2
        await service.aclose()

    asyncio.run(scenario())


def test_idle_trigger_after_quiet_period(tmp_path: Path) -> None:
    async def scenario() -> None:
        store, summaries = _db(tmp_path)
        store.add(_record("mem-1"))
        provider = _Provider()
        service = _service(store, summaries, provider, every_turns=99, idle_seconds=0.05)
        service.notify_turn("s1")
        await _wait_until(lambda: summaries.latest("s1") is not None)
        latest = summaries.latest("s1")
        assert latest is not None
        assert latest.trigger == "auto_idle"
        assert provider.calls == 1
        await service.aclose()

    asyncio.run(scenario())


def test_startup_trigger_catches_up_existing_evidence(tmp_path: Path) -> None:
    async def scenario() -> None:
        store, summaries = _db(tmp_path)
        store.add(_record("mem-1"))
        provider = _Provider()
        service = _service(store, summaries, provider, every_turns=99)
        service.start()
        await _wait_until(lambda: summaries.latest("s1") is not None)
        latest = summaries.latest("s1")
        assert latest is not None
        assert latest.trigger == "auto_startup"
        await service.aclose()
        # 已关闭后不再调度
        service.notify_turn("s1")
        await asyncio.sleep(0.01)
        assert provider.calls == 1

    asyncio.run(scenario())


def test_failure_keeps_old_summary_and_backs_off(tmp_path: Path) -> None:
    async def scenario() -> None:
        store, summaries = _db(tmp_path)
        store.add(_record("mem-1"))
        old = summaries.add("s1", {}, model="old")
        provider = _Provider(["not valid json"])
        service = _service(store, summaries, provider, every_turns=1, retry_base_seconds=60.0)

        service.notify_turn("s1")
        await _wait_until(lambda: service.status("s1")["lastError"] is not None)
        # 第一次自动失败：旧版仍在，没有新版本。
        assert summaries.version_count("s1") == 1
        latest = summaries.latest("s1")
        assert latest is not None
        assert latest.version == old.version
        assert provider.calls == 1
        assert service.status("s1")["retrying"] is True

        # 退避期间再来一轮自动触发也不会继续烧模型调用。
        service.notify_turn("s1")
        await asyncio.sleep(0.05)
        assert provider.calls == 1
        assert summaries.version_count("s1") == 1

        # 手动整理不受退避阻止；失败依旧不覆盖旧摘要。
        try:
            await service.consolidate_now("s1", trigger="manual")
        except SummaryError:
            pass
        else:
            raise AssertionError("非法 JSON 应抛出 SummaryError")
        assert provider.calls == 2
        latest = summaries.latest("s1")
        assert latest is not None
        assert latest.version == old.version
        await service.aclose()

    asyncio.run(scenario())


def test_injected_runtime_does_not_start_auto_by_default(tmp_path: Path) -> None:
    database = Database(tmp_path / "default.db")
    store = MemoryStore(database)
    summary_store = MemorySummaryStore(database, store)
    runtime = ChatRuntime(support_chat.make_settings(tmp_path))
    app = create_app(chat_runtime=runtime, memory_store=store, summary_store=summary_store)
    assert app.state.memory_consolidation is None


class _NotifyStub:
    def __init__(self) -> None:
        self.sessions: list[str] = []

    def notify_turn(self, session_id: str) -> None:
        self.sessions.append(session_id)


class _ChatProvider:
    async def stream(
        self,
        messages: list[dict[str, object]],
        tools: list[dict[str, object]] | None = None,
        params: dict[str, object] | None = None,
    ) -> AsyncIterator[ModelChunk]:
        yield ModelChunk(text="好的")

    async def aclose(self) -> None:
        return None


def test_successful_chat_turn_notifies_consolidation(tmp_path: Path) -> None:
    database = Database(tmp_path / "chat.db")
    conversations = ConversationStore(database)
    store = MemoryStore(database)
    summaries = MemorySummaryStore(database, store)
    runtime = ChatRuntime(
        support_chat.make_settings(tmp_path),
        provider_factory=lambda _config: _ChatProvider(),
        conversations=conversations,
        assembler=ContextAssembler(conversations),
        summaries=summaries,
    )
    app = create_app(
        config=ServerConfig(chunk_delay_s=0.0, bubble_delay_s=0.0),
        chat_runtime=runtime,
        memory_store=store,
        summary_store=summaries,
    )
    with TestClient(app) as client, client.websocket_connect("/ws") as ws:
        stub = _NotifyStub()
        runtime.consolidation = stub  # type: ignore[assignment]
        support_chat.open_session(ws)
        support_chat.send_chat(ws, "今天有点累")
        support_chat.drain_chat(ws)
        assert stub.sessions == ["char-001"]
