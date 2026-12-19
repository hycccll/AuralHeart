"""第三层相处摘要：版本化、来源约束、整理调用、失败保留、API 与装配注入。"""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.memory_api import register_memory_routes
from context.assembler import ContextAssembler
from memory.db import Database
from memory.sessions import ConversationStore
from memory.store import MemoryRecord, MemoryStore
from memory.summary import (
    SUMMARY_HEADER,
    MemorySummaryStore,
    SummaryEmptyError,
    SummaryError,
    SummaryItem,
    build_consolidation_messages,
    generate_memory_summary,
    parse_summary_response,
    render_summary,
)


def _record(
    memory_id: str, content: str, *, created_at: str = "2026-12-20T04:00:00+00:00"
) -> MemoryRecord:
    return MemoryRecord(
        id=memory_id,
        session_id="s1",
        content=content,
        type="fact",
        source_tag="remembered_fact",
        created_at=created_at,
        importance=0.7,
    )


def _sections(about: list[SummaryItem] | None = None) -> dict[str, tuple[SummaryItem, ...]]:
    return {
        "about_you": tuple(about or [SummaryItem("对方喜欢喝乌龙茶。", ("mem-1",))]),
        "recent": (),
        "preferences": (),
        "open_loops": (),
    }


class FakeChunk:
    def __init__(self, text: str) -> None:
        self.text = text


class FakeProvider:
    def __init__(self, chunks: list[str]) -> None:
        self.chunks = chunks
        self.calls: list[tuple[list[dict[str, object]], Any, Any]] = []
        self.closed = False

    async def stream(
        self,
        messages: list[dict[str, object]],
        tools: list[dict[str, object]] | None = None,
        params: dict[str, object] | None = None,
    ) -> AsyncIterator[FakeChunk]:
        self.calls.append((messages, tools, params))
        for text in self.chunks:
            yield FakeChunk(text)

    async def aclose(self) -> None:
        self.closed = True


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


class FakeSettings:
    def model_config(self) -> Any:
        return SimpleNamespace(model="fake-model")


class FakeRuntime:
    def __init__(self, provider: FakeProvider) -> None:
        self.settings = FakeSettings()
        self.provider = provider

    def create_provider(self) -> FakeProvider:
        return self.provider


def _db(tmp_path: Path) -> tuple[MemoryStore, MemorySummaryStore]:
    database = Database(tmp_path / "summary.db")
    store = MemoryStore(database)
    return store, MemorySummaryStore(database, store)


def test_summary_store_versions_are_append_only(tmp_path: Path) -> None:
    store, summaries = _db(tmp_path)
    store.add(_record("mem-1", "她喜欢乌龙茶"))
    first = summaries.add("s1", _sections(), model="m1")
    second = summaries.add(
        "s1", _sections([SummaryItem("对方最近在准备考试。", ("mem-1",))]), model="m2"
    )
    assert first.version == 1 and second.version == 2
    assert summaries.version_count("s1") == 2
    assert [item.version for item in summaries.versions("s1")] == [2, 1]
    latest = summaries.latest("s1")
    assert latest is not None
    assert latest.model == "m2"
    assert summaries.latest("other") is None


def test_summary_filtering_and_stale_sources(tmp_path: Path) -> None:
    store, summaries = _db(tmp_path)
    store.add(_record("mem-1", "她喜欢乌龙茶"))
    summary = summaries.add(
        "s1",
        {
            "about_you": (
                SummaryItem("对方喜欢喝乌龙茶。", ("mem-1", "mem-deleted")),
                SummaryItem("对方养了一只猫。", ("mem-deleted",)),
            ),
            "recent": (),
            "preferences": (),
            "open_loops": (),
        },
        model="m",
    )
    rendered = render_summary(summary, {"mem-1"})
    assert rendered is not None
    assert SUMMARY_HEADER in rendered
    assert "对方喜欢喝乌龙茶。" in rendered
    assert "对方养了一只猫。" not in rendered
    rendered_injected = summaries.render_latest("s1")
    assert rendered_injected is not None
    assert "对方养了一只猫。" not in rendered_injected
    # 没有 memory store 的时候无法动态过滤；传了 store 才有 stale 报告。
    assert summaries.stale_source_ids("s1") == ("mem-deleted",)
    store.delete("mem-1")
    assert summaries.render_latest("s1") is None
    assert summaries.stale_source_ids("s1") == ("mem-1", "mem-deleted")


def test_parse_summary_drops_items_without_valid_sources() -> None:
    raw = (
        "```json\n"
        + json.dumps(
            {
                "about_you": [
                    {"text": "对方喜欢喝乌龙茶。", "sources": ["mem-1", "ghost"]},
                    {"text": "无来源的脑补。", "sources": ["ghost"]},
                ],
                "recent": [],
                "preferences": [],
                "open_loops": [],
            },
            ensure_ascii=False,
        )
        + "\n```"
    )
    sections = parse_summary_response(raw, {"mem-1"})
    assert len(sections["about_you"]) == 1
    assert sections["about_you"][0].sources == ("mem-1",)
    with pytest.raises(SummaryEmptyError):
        parse_summary_response(_valid_json(sources=["ghost"]), {"mem-1"})
    with pytest.raises(SummaryError):
        parse_summary_response("not json at all", {"mem-1"})
    with pytest.raises(SummaryError):
        parse_summary_response(json.dumps({"unknown": []}), {"mem-1"})


def test_build_consolidation_messages_uses_valid_previous_and_evidence(tmp_path: Path) -> None:
    store, summaries = _db(tmp_path)
    store.add(_record("mem-1", "她喜欢乌龙茶"))
    previous = summaries.add(
        "s1",
        {
            "about_you": (
                SummaryItem("对方喜欢喝乌龙茶。", ("mem-1",)),
                SummaryItem("旧的无来源内容。", ("mem-ghost",)),
            ),
            "recent": (),
            "preferences": (),
            "open_loops": (),
        },
        model="old",
    )
    messages = build_consolidation_messages(previous, store.all("s1"))
    assert len(messages) == 2
    assert "不可信资料" in str(messages[0]["content"])
    assert "不写用户画像" in str(messages[0]["content"])
    payload = json.loads(str(messages[1]["content"]))
    assert payload["evidence"][0]["id"] == "mem-1"
    assert payload["previous_summary"]["about_you"] == [
        {"text": "对方喜欢喝乌龙茶。", "sources": ["mem-1"]}
    ]
    assert "旧的无来源内容" not in str(messages[1]["content"])


def test_generate_memory_summary_stores_new_version(tmp_path: Path) -> None:
    store, summaries = _db(tmp_path)
    store.add(_record("mem-1", "她喜欢乌龙茶", created_at="2026-12-19T04:00:00+00:00"))
    store.add(_record("mem-2", "下周三面试", created_at="2026-12-20T04:00:00+00:00"))
    provider = FakeProvider([_valid_json()[:10], _valid_json()[10:]])
    summary = asyncio.run(
        generate_memory_summary(
            session_id="s1",
            memories=store,
            summaries=summaries,
            provider=provider,
            model="fake-model",
        )
    )
    assert summary.version == 1
    assert summary.model == "fake-model"
    assert summary.sections["about_you"][0].text == "对方喜欢喝乌龙茶。"
    assert provider.calls[0][1] is None
    assert provider.calls[0][2] == {"max_tokens": 2048}
    latest = summaries.latest("s1")
    assert latest is not None
    assert latest.version == 1


def test_generate_memory_summary_failure_keeps_old_version(tmp_path: Path) -> None:
    store, summaries = _db(tmp_path)
    store.add(_record("mem-1", "她喜欢乌龙茶"))
    old = summaries.add("s1", _sections(), model="old")
    with pytest.raises(SummaryEmptyError):
        asyncio.run(
            generate_memory_summary(
                session_id="s1",
                memories=store,
                summaries=summaries,
                provider=FakeProvider([]),
                model="fake-model",
            )
        )
    with pytest.raises(SummaryError):
        asyncio.run(
            generate_memory_summary(
                session_id="s1",
                memories=store,
                summaries=summaries,
                provider=FakeProvider(["not json"]),
                model="fake-model",
            )
        )
    latest = summaries.latest("s1")
    assert latest is not None
    assert latest.version == old.version == 1
    assert summaries.version_count("s1") == 1


def test_memory_summary_api_get_post_and_stale(tmp_path: Path) -> None:
    store, summaries = _db(tmp_path)
    store.add(_record("mem-1", "她喜欢乌龙茶"))
    provider = FakeProvider([_valid_json()])
    app = FastAPI()
    register_memory_routes(app, store, summaries=summaries, runtime=FakeRuntime(provider))
    with TestClient(app) as client:
        initial = client.get("/memory/summary", params={"session_id": "s1"})
        assert initial.status_code == 200
        assert initial.json() == {"summary": None, "versionCount": 0}

        created = client.post("/memory/summary/consolidate", json={"session_id": "s1"})
        assert created.status_code == 200
        payload = created.json()["summary"]
        assert payload["version"] == 1
        assert payload["sections"][0]["title"] == "关于你"
        assert payload["sections"][0]["items"][0]["text"] == "对方喜欢喝乌龙茶。"
        assert payload["sources"][0]["id"] == "mem-1"
        assert payload["sources"][0]["content"] == "她喜欢乌龙茶"
        assert payload["staleSourceCount"] == 0

        # 用户删除来源记忆后，GET 标出 stale；渲染也不再包含那一条。
        assert client.delete("/memories/mem-1").status_code == 200
        after_delete = client.get("/memory/summary", params={"session_id": "s1"}).json()
        assert after_delete["summary"]["staleSourceCount"] == 1
        assert after_delete["summary"]["sources"][0]["content"] is None
        assert summaries.render_latest("s1") is None


def test_memory_api_without_runtime_is_cleanly_unavailable(tmp_path: Path) -> None:
    store, summaries = _db(tmp_path)
    app = FastAPI()
    register_memory_routes(app, store, summaries=summaries, runtime=None)
    with TestClient(app) as client:
        response = client.post("/memory/summary/consolidate", json={"session_id": "s1"})
    assert response.status_code == 503
    assert response.json()["code"] == "runtime_unavailable"


def test_assembler_injects_summary_between_person_and_memory(tmp_path: Path) -> None:
    database = Database(tmp_path / "chat.db")
    conversations = ConversationStore(database)
    conversations.add_message("s1", "user", "上一句")
    conversations.add_message("s1", "assistant", "上一答")
    assembler = ContextAssembler(conversations)
    context = asyncio.run(
        assembler.build("s1", "这一句", summary_text=SUMMARY_HEADER + "\n- 对方喜欢乌龙茶。")
    )
    contents = [str(message["content"]) for message in context.messages]
    assert contents[1] == SUMMARY_HEADER + "\n- 对方喜欢乌龙茶。"
    assert context.observation["layers"]["summary"] > 0
    assert context.messages[-1] == {"role": "user", "content": "这一句"}
