"""澄音自己的房间：world_state、tick 开关灯、对话工具「说出口后生效」。"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, cast

from fastapi.testclient import TestClient

from agent.tools import MemoryToolbox, display_tool_name, tool_definitions
from app.main import create_app
from memory.db import Database
from memory.retrieval import MemoryRetriever
from memory.store import MemoryStore
from providers.sse import ModelChunk, ToolCall
from session.chat import ChatRuntime
from session.ws import ServerConfig
from tests import support_chat
from world.policy import desired_lamp
from world.service import WorldService
from world.store import WorldStore
from world.tick import WorldTickService

TZ = timezone(timedelta(hours=8))


def _at(hour: int, minute: int = 0) -> datetime:
    return datetime(2026, 12, 21, hour, minute, tzinfo=TZ)


class _FakeSession:
    opened = True
    closed = False
    character_id = "char-001"

    def __init__(self) -> None:
        self.sent: list[tuple[Any, str]] = []

    async def send(self, message: Any, trace_id: str) -> None:
        self.sent.append((message, trace_id))


class _FakeHub:
    def __init__(self, session: _FakeSession | None) -> None:
        self.session = session

    def get(self, character_id: str) -> _FakeSession | None:
        return self.session if character_id == "char-001" else None

    def characters(self) -> tuple[str, ...]:
        return ("char-001",) if self.session is not None else ()


def test_world_store_lamp_roundtrip_is_idempotent(tmp_path: Path) -> None:
    store = WorldStore(Database(tmp_path / "world.db"))
    initial = store.get("char-001")
    assert initial.lamp_on is False
    assert initial.lamp_changed_at is None

    state, changed = store.set_lamp(
        "char-001", True, reason="天黑了", source="tick", at=_at(18, 30).isoformat()
    )
    assert changed is True
    assert state.lamp_on is True
    assert state.lamp_changed_by == "tick"
    assert store.get("char-001") == state

    again, changed_again = store.set_lamp(
        "char-001", True, reason="别的理由", source="dialogue", at=_at(19, 0).isoformat()
    )
    assert changed_again is False
    assert again == state  # 幂等：值没变不刷新 reason/changed_at
    assert "char-001" in store.list_session_ids()


def test_desired_lamp_follows_simple_evening_schedule() -> None:
    assert desired_lamp(_at(12, 0)) is None
    assert desired_lamp(_at(18, 29)) is None
    evening = desired_lamp(_at(18, 30))
    assert evening is not None and evening.on is True
    assert desired_lamp(_at(23, 29)) is not None
    late = desired_lamp(_at(23, 30))
    assert late is not None and late.on is False
    assert desired_lamp(_at(3, 0)) is not None
    assert desired_lamp(_at(6, 29)) is not None
    assert desired_lamp(_at(6, 30)) is None


def test_tick_turns_lamp_on_in_evening_and_off_at_night(tmp_path: Path) -> None:
    world = WorldService(WorldStore(Database(tmp_path / "world.db")))
    tick = WorldTickService(world, interval_s=1.0)

    actions = asyncio.run(tick.tick_once(now=_at(18, 30), session_ids=["char-001"]))
    assert len(actions) == 1
    assert actions[0].kind == "lamp" and actions[0].value is True
    assert actions[0].source == "tick"
    assert world.get_state("char-001").lamp_on is True
    # 同一拍重复：幂等，不再产生动作
    assert asyncio.run(tick.tick_once(now=_at(18, 31), session_ids=["char-001"])) == []

    off_actions = asyncio.run(tick.tick_once(now=_at(23, 30), session_ids=["char-001"]))
    assert len(off_actions) == 1 and off_actions[0].value is False
    assert world.get_state("char-001").lamp_on is False
    # 白天不主动改灯
    assert asyncio.run(tick.tick_once(now=_at(12, 0), session_ids=["char-001"])) == []


def test_tick_respects_recent_dialogue_choice_then_resumes(tmp_path: Path) -> None:
    world = WorldService(WorldStore(Database(tmp_path / "world.db")))
    tick = WorldTickService(world, interval_s=1.0, manual_grace_s=600.0)

    asyncio.run(world.apply_lamp("char-001", True, reason="tick", source="tick", now=_at(18, 30)))
    asyncio.run(
        world.apply_lamp(
            "char-001", False, reason="我想先关一会儿", source="dialogue", now=_at(20, 0)
        )
    )
    # 她要关灯，tick 在宽限期内不把自己的意愿强加回去
    assert asyncio.run(tick.tick_once(now=_at(20, 5), session_ids=["char-001"])) == []
    # 10 分钟后恢复作息
    resumed = asyncio.run(tick.tick_once(now=_at(20, 15), session_ids=["char-001"]))
    assert len(resumed) == 1 and resumed[0].value is True
    assert world.get_state("char-001").lamp_changed_by == "tick"


def test_world_service_broadcasts_action_start_then_snapshot(tmp_path: Path) -> None:
    session = _FakeSession()
    hub = _FakeHub(session)
    world = WorldService(WorldStore(Database(tmp_path / "world.db")), cast(Any, hub))

    action = asyncio.run(
        world.apply_lamp("char-001", True, reason="天黑了", source="tick", now=_at(18, 30))
    )
    assert action is not None
    assert [message.type for message, _ in session.sent] == ["action.start", "world.snapshot"]
    start, _ = session.sent[0]
    assert start.payload.actionId == action.action_id
    assert start.payload.kind == "lamp"
    assert start.payload.value is True
    snapshot, _ = session.sent[1]
    assert snapshot.payload.lampOn is True
    assert snapshot.payload.lampChangedBy == "tick"
    assert snapshot.payload.lampReason == "天黑了"


def test_world_context_line_reports_time_and_lamp(tmp_path: Path) -> None:
    world = WorldService(WorldStore(Database(tmp_path / "world.db")))
    line = world.context_line("char-001", now=_at(22, 5))
    assert "22:05" in line
    assert "台灯关着" in line
    assert "你自己" in line


def test_room_lamp_tool_only_offered_when_include_room() -> None:
    default_names = {tool["function"]["name"] for tool in tool_definitions()}
    assert "room_lamp" not in default_names
    all_names = {tool["function"]["name"] for tool in tool_definitions(include_room=True)}
    assert "room_lamp" in all_names
    assert display_tool_name("room_lamp") == "room.lamp"


class _RoomLampProvider:
    def __init__(self, arguments: str) -> None:
        self.arguments = arguments
        self.calls: list[list[dict[str, object]]] = []
        self.tools_seen: list[list[dict[str, Any]] | None] = []

    async def stream(
        self,
        messages: list[dict[str, object]],
        tools: list[dict[str, object]] | None = None,
        params: dict[str, object] | None = None,
    ) -> AsyncIterator[ModelChunk]:
        self.calls.append([dict(message) for message in messages])
        self.tools_seen.append(tools)
        if len(self.calls) == 1:
            yield ModelChunk(
                tool_calls=(ToolCall(id="call-lamp", name="room_lamp", arguments=self.arguments),)
            )
            return
        yield ModelChunk(text="是有点暗。我把台灯打开。")

    async def aclose(self) -> None:
        return None


def test_dialogue_tool_lights_lamp_only_after_chat_done(tmp_path: Path) -> None:
    settings = support_chat.make_settings(tmp_path)
    settings.patch({"tools_enabled": True})
    world_db = Database(tmp_path / "world.db")
    memory_db = Database(tmp_path / "memory.db")
    world_store = WorldStore(world_db)
    world = WorldService(world_store)
    provider = _RoomLampProvider('{"on": true, "reason": "确实有点暗"}')
    runtime = ChatRuntime(
        settings,
        provider_factory=lambda _config: provider,
        retriever=MemoryRetriever(MemoryStore(memory_db)),
        tools=MemoryToolbox(MemoryStore(memory_db)),
        world=world,
    )
    app = create_app(
        config=ServerConfig(chunk_delay_s=0.0, bubble_delay_s=0.0),
        settings_service=settings,
        chat_runtime=runtime,
        memory_store=MemoryStore(memory_db),
        world_service=world,
        enable_world_tick=False,
    )

    with TestClient(app) as client, client.websocket_connect("/ws") as ws:
        support_chat.open_session(ws)
        snapshot = ws.receive_json()
        assert snapshot["type"] == "world.snapshot"
        assert snapshot["traceId"] == "trace-open"
        assert snapshot["payload"]["lampOn"] is False

        support_chat.send_chat(ws, "这么晚了你那儿不开灯不黑吗")
        frames: list[dict[str, Any]] = []
        while True:
            frame = ws.receive_json()
            frames.append(frame)
            if frame["type"] == "chat.done":
                break
        # 帧顺序：工具只登记，整个回复（到 chat.done）期间没有 action.start。
        assert not any(frame["type"] == "action.start" for frame in frames)

        action_frame = ws.receive_json()
        snapshot_frame = ws.receive_json()

    assert action_frame["type"] == "action.start"
    payload = action_frame["payload"]
    assert payload["kind"] == "lamp"
    assert payload["value"] is True
    assert payload["source"] == "dialogue"
    assert payload["reason"] == "确实有点暗"
    assert snapshot_frame["type"] == "world.snapshot"
    assert snapshot_frame["payload"]["lampOn"] is True
    assert snapshot_frame["payload"]["lampChangedBy"] == "dialogue"

    assert world_store.get("char-001").lamp_on is True
    # 两轮模型调用：先看到房间现状+room_lamp 工具，再看到 queued 工具结果后说回复。
    first_messages = provider.calls[0]
    assert any("台灯关着" in str(message.get("content")) for message in first_messages)
    tool_names = [tool["function"]["name"] for tool in provider.tools_seen[0] or []]
    assert "room_lamp" in tool_names
    assert len(provider.calls) == 2
    tool_messages = [m for m in provider.calls[1] if m.get("role") == "tool"]
    assert tool_messages and "queued" in str(tool_messages[0].get("content"))
