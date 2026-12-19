"""调试模式：内存 trace 环形缓冲、开关（默认关不采集）、上下文/检索/思考记录与 HTTP 读取清空。"""

from __future__ import annotations

from pathlib import Path
from typing import Any, cast

import httpx2

from memory.retrieval import Candidate, MemoryRetriever
from providers.provider import ModelConfig, ModelProvider
from session.chat import ChatRuntime
from session.debug_trace import DebugTraceStore
from tests import support_chat


class _StaticRetriever:
    def __init__(self) -> None:
        self.injected: list[str] = []

    def retrieve(
        self,
        query: str,
        session_id: str,
        intent: str | None = None,
        k: int = 5,
    ) -> list[Candidate]:
        return [
            Candidate(
                id="mem-1",
                content="她说下周三要去面试",
                type="fact",
                source_tag="remembered_fact",
                created_at="2026-12-10T10:00:00+00:00",
                importance=0.8,
                score=0.612345,
            )
        ]

    def mark_injected(self, memory_ids: list[str]) -> None:
        self.injected.extend(memory_ids)


def _runtime(
    tmp_path: Path,
    upstream_app: Any,
    *,
    debug_enabled: bool,
    store: DebugTraceStore,
    retriever: Any = None,
) -> ChatRuntime:
    service = support_chat.make_settings(tmp_path)
    service.patch({"debug_enabled": debug_enabled})

    def factory(config: ModelConfig) -> ModelProvider:
        return ModelProvider(config, transport=httpx2.ASGITransport(app=upstream_app))

    return ChatRuntime(
        service,
        provider_factory=factory,
        debug=store,
        retriever=cast(MemoryRetriever, retriever) if retriever is not None else None,
    )


def test_debug_trace_store_ring_buffer_filter_and_clear() -> None:
    store = DebugTraceStore(max_traces=2)
    store.record({"turnId": "1", "sessionId": "s1"})
    store.record({"turnId": "2", "sessionId": "s2"})
    store.record({"turnId": "3", "sessionId": "s1"})

    assert [item["turnId"] for item in store.recent()] == ["3", "2"]
    assert [item["turnId"] for item in store.recent(limit=1)] == ["3"]
    assert [item["turnId"] for item in store.recent(limit=99, session_id="s1")] == ["3"]
    assert len(store) == 2
    store.clear()
    assert store.recent() == []


def test_debug_off_records_nothing(tmp_path: Path) -> None:
    upstream_app = support_chat.upstream(
        support_chat.sse(
            [
                support_chat.delta(reasoning_content="这段思考不应被保留"),
                support_chat.delta(content="好"),
                support_chat.finish("stop"),
            ]
        )
    )
    store = DebugTraceStore()
    runtime = _runtime(tmp_path, upstream_app, debug_enabled=False, store=store)

    with (
        support_chat.app_for(runtime) as client,
        client.websocket_connect("/ws") as ws,
    ):
        support_chat.open_session(ws)
        support_chat.send_chat(ws, "你好")
        support_chat.drain_chat(ws)
        payload = client.get("/debug/traces").json()

    assert len(store) == 0
    assert payload["enabled"] is False
    assert payload["traces"] == []


def test_debug_on_records_context_retrieval_reasoning_bubbles_feeling(tmp_path: Path) -> None:
    feeling = (
        '<!--feeling {"emotion":"joy","trust":0.8,"attachment":0.7,'
        '"security":0.6,"connection":0.9}-->'
    )
    upstream_app = support_chat.upstream(
        support_chat.sse(
            [
                support_chat.delta(reasoning_content="先想一下：她问的是面试。"),
                support_chat.delta(content="当然记得。"),
                support_chat.delta(content=f"|||下周三面试。{feeling}"),
                support_chat.finish("stop"),
            ]
        )
    )
    store = DebugTraceStore()
    retriever = _StaticRetriever()
    runtime = _runtime(tmp_path, upstream_app, debug_enabled=True, store=store, retriever=retriever)

    with support_chat.app_for(runtime) as client:
        with client.websocket_connect("/ws") as ws:
            support_chat.open_session(ws)
            support_chat.send_chat(ws, "还记得我面试的事吗")
            support_chat.drain_chat(ws)

        payload = client.get("/debug/traces", params={"limit": 5, "session_id": "char-001"}).json()
        assert payload["enabled"] is True
        trace = payload["traces"][0]
        assert trace["turnId"]
        assert trace["sessionId"] == "char-001"
        assert trace["userTexts"] == ["还记得我面试的事吗"]
        assert trace["intent"] == "事实"
        assert trace["model"] == support_chat.MODEL

        assert trace["context"][0]["role"] == "system"
        assert trace["context"][-1] == {"role": "user", "content": "还记得我面试的事吗"}
        assert trace["retrieval"] == [
            {
                "id": "mem-1",
                "content": "她说下周三要去面试",
                "type": "fact",
                "sourceTag": "remembered_fact",
                "createdAt": "2026-12-10T10:00:00+00:00",
                "importance": 0.8,
                "score": 0.612345,
            }
        ]
        assert trace["reasoning"] == "先想一下：她问的是面试。"
        assert trace["bubbles"] == ["当然记得。", "下周三面试。"]
        assert trace["feeling"]["emotion"] == "joy"
        assert trace["finishReason"] == "stop"
        assert retriever.injected == ["mem-1"]

        assert client.delete("/debug/traces").json() == {"cleared": True}
        assert store.recent() == []
