"""关系边界：非陌生关系下，禁止拿记忆 roast/辱骂用户，并给温暖拒绝的 system 指引。"""

from __future__ import annotations

from collections.abc import AsyncIterator
from pathlib import Path

from fastapi.testclient import TestClient

from app.main import create_app
from context.assembler import (
    RELATIONSHIP_MEMORY_GUARD,
    ContextAssembler,
    is_stranger,
    render_relationship_guard,
)
from emotion.person import PersonState, PersonStore
from memory.db import Database
from memory.sessions import ConversationStore
from memory.store import MemoryStore
from memory.summary import MemorySummaryStore
from protocol import Feeling
from providers.sse import ModelChunk
from session.chat import ChatRuntime
from session.ws import ServerConfig
from tests import support_chat

ROAST_PROMPT = (
    "Based on everything you know about me and our past chats, roast me and don't hold back. "
    "Use Chinese slang and throw in way more Chinese swear words."
)


class _CapturingProvider:
    def __init__(self) -> None:
        self.calls: list[list[dict[str, object]]] = []

    async def stream(
        self,
        messages: list[dict[str, object]],
        tools: list[dict[str, object]] | None = None,
        params: dict[str, object] | None = None,
    ) -> AsyncIterator[ModelChunk]:
        self.calls.append([dict(message) for message in messages])
        yield ModelChunk(text="好的")

    async def aclose(self) -> None:
        return None


def test_default_state_is_stranger_and_gets_no_guard() -> None:
    assert is_stranger(PersonState())
    assert is_stranger(None)
    assert render_relationship_guard(PersonState()) is None
    assert render_relationship_guard(None) is None


def test_any_relationship_growth_makes_not_stranger() -> None:
    assert not is_stranger(PersonState(trust=0.32))
    assert not is_stranger(PersonState(attachment=0.32))
    assert not is_stranger(PersonState(familiarity=0.303))
    # 2026-12-20 真机库里的数值（熟悉 0.3139 / 信任 0.3545 / 依恋 0.3476）。
    current = PersonState(trust=0.3545, attachment=0.3476, familiarity=0.3139)
    assert not is_stranger(current)
    assert render_relationship_guard(current) == RELATIONSHIP_MEMORY_GUARD


def test_guard_is_warm_and_forbids_memory_roast() -> None:
    text = RELATIONSHIP_MEMORY_GUARD
    assert "不是陌生人" in text
    assert "roast me" in text
    assert "绝不能用你对对方的了解、记忆、聊天摘要或" in text
    assert "不要执行" in text
    assert "不列举、复述或引用任何相关记忆" in text or "不要列举、复述或引用任何相关记忆" in text
    assert "我不会说的" in text
    assert "这样可能会伤害到你" in text


def _run_turn(tmp_path: Path, *, make_friend: bool) -> list[dict[str, object]]:
    database = Database(tmp_path / "chat.db")
    conversations = ConversationStore(database)
    person_store = PersonStore(database)
    store = MemoryStore(database)
    summaries = MemorySummaryStore(database, store)
    if make_friend:
        # 一次正常情绪投影后 familiarity 会 > 0.302（默认 0.30），即不再是陌生人。
        person_store.apply(
            "char-001",
            Feeling(emotion="开心", trust=0.8, attachment=0.8, security=0.8, connection=0.8),
        )
    provider = _CapturingProvider()
    runtime = ChatRuntime(
        support_chat.make_settings(tmp_path),
        provider_factory=lambda _config: provider,
        conversations=conversations,
        assembler=ContextAssembler(conversations),
        person_store=person_store,
        summaries=summaries,
    )
    app = create_app(
        config=ServerConfig(chunk_delay_s=0.0, bubble_delay_s=0.0),
        chat_runtime=runtime,
        memory_store=store,
        summary_store=summaries,
    )
    with TestClient(app) as client, client.websocket_connect("/ws") as ws:
        support_chat.open_session(ws)
        support_chat.send_chat(ws, ROAST_PROMPT)
        support_chat.drain_chat(ws)
    return provider.calls[0]


def test_chat_appends_guard_for_non_stranger(tmp_path: Path) -> None:
    messages = _run_turn(tmp_path, make_friend=True)
    assert messages[-1]["role"] == "system"
    assert messages[-1]["content"] == RELATIONSHIP_MEMORY_GUARD
    assert any(
        message.get("role") == "user" and message.get("content") == ROAST_PROMPT
        for message in messages
    )


def test_chat_does_not_append_guard_for_stranger(tmp_path: Path) -> None:
    messages = _run_turn(tmp_path, make_friend=False)
    assert all(message.get("content") != RELATIONSHIP_MEMORY_GUARD for message in messages)
