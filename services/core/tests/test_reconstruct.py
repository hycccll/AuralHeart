"""记忆重建：低 D 触发、证据约束、Q_recon、refs 新条目追加、原文不变与失败回退。"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

from memory.db import Database
from memory.reconstruct import (
    fragments_for,
    q_recon_score,
    reconstruction_needed,
)
from memory.retrieval import Candidate, MemoryRetriever
from memory.store import MemoryRecord, MemoryStore
from memory.writeback import MemoryWriteback
from providers.sse import ModelChunk
from session.chat import ChatRuntime, _build_messages
from session.ws import ClientSession
from tests import support_chat

OLD_CONTENT = "我下周三要去面试"
RECONSTRUCTED = "我好像记得，下周三要去面试。"


class _FakeProvider:
    def __init__(self, *, text: str = RECONSTRUCTED, fail: bool = False) -> None:
        self.text = text
        self.fail = fail
        self.calls: list[list[dict[str, object]]] = []

    async def stream(
        self,
        messages: list[dict[str, object]],
        tools: list[dict[str, object]] | None = None,
        params: dict[str, object] | None = None,
    ) -> AsyncIterator[ModelChunk]:
        self.calls.append([dict(message) for message in messages])
        if self.fail:
            raise RuntimeError("reconstruction failed")
        yield ModelChunk(text=self.text)

    async def aclose(self) -> None:
        return None


def _old_record(**overrides: object) -> MemoryRecord:
    values: dict[str, Any] = {
        "id": "mem-old",
        "session_id": "char-001",
        "content": OLD_CONTENT,
        "type": "fact",
        "source_tag": "remembered_fact",
        "created_at": "2025-06-01T10:00:00+00:00",
        "importance": 0.0,
    }
    values.update(overrides)
    return MemoryRecord(**values)


def _runtime(tmp_path: Path) -> tuple[ChatRuntime, MemoryStore, MemoryWriteback]:
    store = MemoryStore(Database(tmp_path / "memory.db"))
    store.add(_old_record())
    writeback = MemoryWriteback(store)
    runtime = ChatRuntime(
        support_chat.make_settings(tmp_path),
        writeback=writeback,
        retriever=MemoryRetriever(store),
    )
    return runtime, store, writeback


async def _build(
    runtime: ChatRuntime, provider: _FakeProvider
) -> tuple[list[dict[str, object]], list[Candidate]]:
    session = cast(ClientSession, SimpleNamespace(character_id="char-001"))
    messages, _observation, candidates = await _build_messages(
        session, ["还记得我面试的事吗"], runtime, provider, "turn-recon"
    )
    assert runtime.writeback is not None
    await runtime.writeback.drain()
    return messages, candidates


def test_fragments_respect_f0_and_q_recon_prefers_evidence() -> None:
    record = _old_record(content="第一句。第二句。第三句。", f0=2)
    assert fragments_for(record) == ["第一句", "第二句"]

    evidence_only = q_recon_score("我下周三要去面试", [OLD_CONTENT])
    invented = q_recon_score("我下周三要去火星看海", [OLD_CONTENT])
    assert evidence_only == 1.0
    assert invented < evidence_only


def test_reconstruction_needed_is_d_based_and_only_for_remembered_fact() -> None:
    base = Candidate(
        id="m",
        content="x",
        type="fact",
        source_tag="remembered_fact",
        created_at="2025-01-01T00:00:00+00:00",
        importance=0.5,
        score=0.6,
        detail=0.2,
    )
    assert reconstruction_needed(base) is True
    assert reconstruction_needed(replace(base, detail=0.5)) is False
    assert reconstruction_needed(replace(base, source_tag="reconstructed_detail")) is False


def test_low_detail_memory_is_reconstructed_into_new_appended_record(tmp_path: Path) -> None:
    runtime, store, _writeback = _runtime(tmp_path)
    provider = _FakeProvider()
    original_before = store.get("mem-old")

    messages, candidates = asyncio.run(_build(runtime, provider))

    assert len(provider.calls) == 1
    assert "重建" in str(provider.calls[0][0]["content"])
    assert OLD_CONTENT in str(provider.calls[0][1]["content"])
    assert len(candidates) == 1
    reflected = candidates[0]
    assert reflected.source_tag == "reconstructed_detail"
    assert reflected.content == RECONSTRUCTED
    assert reflected.refs == ("mem-old",)
    assert RECONSTRUCTED in str(messages[0]["content"])

    records = store.recent("char-001")
    reconstructions = [record for record in records if record.source_tag == "reconstructed_detail"]
    assert len(reconstructions) == 1
    new = reconstructions[0]
    assert new.content == RECONSTRUCTED
    assert new.refs == ("mem-old",)
    assert new.reasoning is not None and new.reasoning.startswith("Q_recon=")
    assert new.id != "mem-old"
    original_after = store.get("mem-old")
    assert original_after is not None
    assert original_after.content == original_before.content  # type: ignore[union-attr]
    assert original_after.source_tag == "remembered_fact"
    assert original_after.refs == ()


def test_reconstruction_failure_falls_back_to_original_candidate(tmp_path: Path) -> None:
    runtime, store, _writeback = _runtime(tmp_path)
    provider = _FakeProvider(fail=True)

    messages, candidates = asyncio.run(_build(runtime, provider))

    assert candidates[0].source_tag == "remembered_fact"
    assert candidates[0].content == OLD_CONTENT
    assert len(store.recent("char-001")) == 1
    assert OLD_CONTENT in str(messages[0]["content"])
