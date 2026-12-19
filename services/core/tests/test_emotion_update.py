"""M5-1 集成：feeling → PersonState → emotion.update；下一轮 prompt 带入关系语气。"""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import httpx2

from context.assembler import ContextAssembler
from emotion.person import PersonState, PersonStore, project_feeling
from memory.db import Database
from memory.sessions import ConversationStore
from protocol import Feeling
from providers.provider import ModelConfig, ModelProvider
from providers.sse import ModelChunk
from session.chat import ChatRuntime
from tests import support_chat

FEELING = Feeling(emotion="joy", trust=0.8, attachment=0.7, security=0.6, connection=0.9)
FEELING_PAYLOAD = FEELING.model_dump()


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


def _runtime_with_person(tmp_path: Path, upstream_app: Any, store: PersonStore) -> ChatRuntime:
    def factory(config: ModelConfig) -> ModelProvider:
        return ModelProvider(config, transport=httpx2.ASGITransport(app=upstream_app))

    return ChatRuntime(
        support_chat.make_settings(tmp_path), provider_factory=factory, person_store=store
    )


def test_feeling_updates_person_state_and_emits_emotion_update(tmp_path: Path) -> None:
    feeling = json.dumps(FEELING_PAYLOAD, ensure_ascii=False)
    upstream_app = support_chat.upstream(
        support_chat.sse(
            [
                support_chat.delta(content=f"好呀<!--feeling {feeling}-->"),
                support_chat.finish("stop"),
            ]
        )
    )
    store = PersonStore(Database(tmp_path / "person.db"))
    runtime = _runtime_with_person(tmp_path, upstream_app, store)

    with (
        support_chat.app_for(runtime) as client,
        client.websocket_connect("/ws") as ws,
    ):
        support_chat.open_session(ws)
        support_chat.send_chat(ws, "你好")
        frames, deltas = _read_turn(ws)

    assert "".join(deltas) == "好呀"
    types = [frame["type"] for frame in frames]
    assert types.count("emotion.update") == 1
    assert types.index("emotion.update") < types.index("chat.done")
    update = next(frame for frame in frames if frame["type"] == "emotion.update")
    assert update["traceId"] == "trace-chat"
    assert update["payload"]["feeling"] == FEELING_PAYLOAD
    assert update["payload"]["state"] == {
        "valence": 0.7,
        "arousal": 0.7,
        "energy": 0.9,
        "closeness": 0.8,
        "moodLabel": "joy",
    }

    saved = store.get("char-001")
    assert saved == project_feeling(PersonState(), FEELING)
    assert saved.trust > PersonState().trust
    assert saved.attachment > PersonState().attachment


class _CapturingProvider:
    def __init__(self) -> None:
        self.messages: list[dict[str, object]] = []

    async def stream(
        self,
        messages: list[dict[str, object]],
        tools: list[dict[str, object]] | None = None,
        params: dict[str, object] | None = None,
    ) -> AsyncIterator[ModelChunk]:
        self.messages = [dict(message) for message in messages]
        yield ModelChunk(text="嗯")

    async def aclose(self) -> None:
        return None


def test_next_turn_prompt_includes_tone_for_raised_person_state(tmp_path: Path) -> None:
    db = Database(tmp_path / "chat.db")
    service = support_chat.make_settings(tmp_path)
    conversations = ConversationStore(db)
    store = PersonStore(db)
    joyful = Feeling(emotion="joy", trust=0.9, attachment=0.9, security=0.9, connection=0.9)
    for _ in range(30):
        store.apply("char-001", joyful)
    assert store.get("char-001").trust >= 0.7
    assert store.get("char-001").attachment >= 0.7

    provider = _CapturingProvider()
    runtime = ChatRuntime(
        service,
        provider_factory=lambda _config: provider,
        conversations=conversations,
        assembler=ContextAssembler(conversations),
        person_store=store,
    )

    with (
        support_chat.app_for(runtime) as client,
        client.websocket_connect("/ws") as ws,
    ):
        support_chat.open_session(ws)
        support_chat.send_chat(ws, "你好")
        support_chat.drain_chat(ws)

    system_prompt = str(provider.messages[0]["content"])
    assert "【关系语气】" in system_prompt
    assert "亲近" in system_prompt and "依恋" in system_prompt
    assert system_prompt.startswith("你是澄音")
