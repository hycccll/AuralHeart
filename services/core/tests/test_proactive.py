"""主动发起（沉默关心 MVP）：策略门槛单测 + WS 端到端集成。"""

from __future__ import annotations

from collections.abc import AsyncIterator
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from time import monotonic, sleep
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.main import create_app
from context.assembler import ContextAssembler
from emotion.person import PersonState
from memory.db import Database
from memory.sessions import ConversationStore
from providers.sse import ModelChunk
from session.chat import PROACTIVE_IDLE_NUDGE, ChatRuntime
from session.proactive import (
    ProactiveSettings,
    evaluate_idle_proactive,
    in_quiet_hours,
    relationship_gate,
)
from tests import support_chat


def _settings(*, enabled: bool = True, **overrides: Any) -> ProactiveSettings:
    base = ProactiveSettings(
        enabled=enabled,
        idle_minutes=180,
        daily_limit=2,
        min_gap_minutes=120,
        quiet_start="00:00",
        quiet_end="00:00",
    )
    return replace(base, **overrides)


def _eval(now: datetime, settings: ProactiveSettings, **overrides: Any) -> tuple[bool, str]:
    values: dict[str, Any] = {
        "now": now,
        "settings": settings,
        "last_user_at": now - timedelta(hours=4),
        "last_proactive_at": None,
        "sent_today": 0,
        "latest_role": "assistant",
        "latest_proactive": False,
    }
    values.update(overrides)
    return evaluate_idle_proactive(**values)


NOW = datetime(2026, 12, 19, 12, 0, tzinfo=UTC)


def test_idle_gate_disabled_and_not_idle() -> None:
    assert _eval(NOW, _settings(enabled=False)) == (False, "disabled")
    assert _eval(NOW, _settings(idle_minutes=600)) == (False, "not_idle")
    assert _eval(NOW, _settings(), last_user_at=None) == (False, "no_history")


def test_idle_gate_respects_last_message_and_limits() -> None:
    assert _eval(NOW, _settings(), latest_role="user") == (False, "last_not_assistant")
    assert _eval(NOW, _settings(), latest_proactive=True) == (False, "unanswered_proactive")
    assert _eval(NOW, _settings(), sent_today=2) == (False, "daily_limit")
    assert _eval(NOW, _settings(), sent_today=3) == (False, "daily_limit")
    assert _eval(NOW, _settings(), last_proactive_at=NOW - timedelta(minutes=30)) == (
        False,
        "min_gap",
    )
    assert _eval(NOW, _settings(), last_proactive_at=NOW - timedelta(hours=3)) == (True, "due")


def test_quiet_hours_wraps_midnight_and_can_be_disabled() -> None:
    assert in_quiet_hours(datetime(2026, 1, 1, 23, 30).time(), "23:00", "08:00") is True
    assert in_quiet_hours(datetime(2026, 1, 1, 7, 59).time(), "23:00", "08:00") is True
    assert in_quiet_hours(datetime(2026, 1, 1, 8, 0).time(), "23:00", "08:00") is False
    assert in_quiet_hours(datetime(2026, 1, 1, 12, 0).time(), "23:00", "08:00") is False
    assert in_quiet_hours(datetime(2026, 1, 1, 12, 0).time(), "00:00", "00:00") is False

    quiet = _settings(quiet_start="23:00", quiet_end="08:00")
    # NOW 是 UTC 12:00；用 UTC 时区推进的 now 不保证落在本地安静时段，直接测纯函数更稳。
    assert in_quiet_hours(NOW.time(), "23:00", "08:00") is False
    assert quiet.quiet_start == "23:00"


def test_relationship_gate_multiplies_idle_and_blocks_low_trust_or_boundary() -> None:
    assert relationship_gate(PersonState(trust=0.1, attachment=0.5, boundary_comfort=0.5)) == (
        1.0,
        "low_trust",
    )
    assert relationship_gate(PersonState(trust=0.5, boundary_comfort=0.2))[1] == (
        "low_boundary_comfort"
    )
    assert relationship_gate(PersonState())[0] == pytest.approx(1.5)  # trust .3 < .4
    assert relationship_gate(PersonState(trust=0.5, attachment=0.2))[0] == pytest.approx(1.25)
    assert relationship_gate(PersonState(trust=0.5, boundary_comfort=0.4))[0] == pytest.approx(1.5)
    assert relationship_gate(PersonState(trust=0.5, loss=0.5))[0] == pytest.approx(1.25)
    high = PersonState(trust=0.8, attachment=0.8, boundary_comfort=0.6)
    assert relationship_gate(high, "欣慰")[0] == pytest.approx(0.85)
    assert relationship_gate(high, "悲伤")[0] == pytest.approx(1.25)
    assert relationship_gate(high, "平静")[0] == pytest.approx(0.85)


def test_relationship_modulation_comes_after_hard_limits() -> None:
    low = PersonState(trust=0.1, attachment=0.5, boundary_comfort=0.5)
    assert _eval(NOW, _settings(), person=low) == (False, "low_trust")
    assert _eval(NOW, _settings(), person=low, sent_today=2) == (False, "daily_limit")
    assert _eval(NOW, _settings(), person=low, latest_role="user") == (False, "last_not_assistant")

    high = PersonState(trust=0.8, attachment=0.8, boundary_comfort=0.6)
    last_user = NOW - timedelta(minutes=200)
    assert _eval(NOW, _settings(), last_user_at=last_user, person=high, last_emotion="欣慰") == (
        True,
        "due",
    )
    assert _eval(NOW, _settings(), last_user_at=last_user, person=high, last_emotion="悲伤") == (
        False,
        "relationship_not_idle",
    )
    assert _eval(NOW, _settings(), last_user_at=last_user, person=PersonState()) == (
        False,
        "relationship_not_idle",
    )


class _RecordingProvider:
    def __init__(self, reply: str = "在干嘛呢|||忽然想起你") -> None:
        self.reply = reply
        self.calls: list[list[dict[str, object]]] = []

    async def stream(
        self,
        messages: list[dict[str, object]],
        tools: list[dict[str, object]] | None = None,
        params: dict[str, object] | None = None,
    ) -> AsyncIterator[ModelChunk]:
        self.calls.append([dict(message) for message in messages])
        for char in self.reply:
            yield ModelChunk(text=char)

    async def aclose(self) -> None:
        return None


def _runtime(tmp_path: Path, provider: _RecordingProvider) -> tuple[ChatRuntime, ConversationStore]:
    conversations = ConversationStore(Database(tmp_path / "chat.db"))
    service = support_chat.make_settings(tmp_path)
    runtime = ChatRuntime(
        service,
        provider_factory=lambda _config: provider,
        conversations=conversations,
        assembler=ContextAssembler(conversations),
    )
    return runtime, conversations


def _read_proactive_turn(ws: Any) -> tuple[dict[str, Any], list[dict[str, Any]], dict[str, Any]]:
    accepted = ws.receive_json()
    assert accepted["type"] == "chat.accepted", accepted
    assert accepted["payload"]["kind"] == "proactive"
    assert accepted["payload"]["userMessageIds"] == []
    deltas: list[dict[str, Any]] = []
    while True:
        message = ws.receive_json()
        if message["type"] == "chat.delta":
            deltas.append(message["payload"])
        elif message["type"] == "chat.done":
            return accepted["payload"], deltas, message["payload"]
        else:
            raise AssertionError(message)


def test_proactive_generation_and_no_repeat_without_user_reply(tmp_path: Path) -> None:
    provider = _RecordingProvider()
    runtime, conversations = _runtime(tmp_path, provider)
    now = datetime.now(UTC)
    old = (now - timedelta(hours=4)).isoformat(timespec="seconds")
    conversations.add_message("char-001", "user", "最近好累", created_at=old)
    conversations.add_message("char-001", "assistant", "辛苦啦，先歇一会儿", created_at=old)
    runtime.settings.patch(
        {
            "proactive_enabled": True,
            "proactive_idle_minutes": 180,
            "proactive_daily_limit": 2,
            "proactive_min_gap_minutes": 120,
            "proactive_quiet_start": "00:00",
            "proactive_quiet_end": "00:00",
        }
    )
    app = create_app(chat_runtime=runtime)
    service = app.state.proactive_service

    with TestClient(app) as client, client.websocket_connect("/ws") as ws:
        support_chat.open_session(ws)
        # open_session 只是把帧发出去；下面绕开了 WS 队列直接调 scan，需先等服务端
        # 把连接登记进 hub，否则 CI 慢一点就会读到 not opened / 没有 session 而假失败。
        deadline = monotonic() + 2.0
        while "char-001" not in app.state.hub.characters():
            assert monotonic() < deadline, "session.open 未在 2 秒内完成"
            sleep(0.01)
        portal = client.portal
        assert portal is not None
        sent = portal.call(service.scan, now)
        assert sent == ["char-001"]

        accepted, deltas, done = _read_proactive_turn(ws)
        texts: dict[str, str] = {}
        for delta in deltas:
            texts[delta["messageId"]] = texts.get(delta["messageId"], "") + delta["text"]
        assert list(texts.values()) == ["在干嘛呢", "忽然想起你"]
        assert done["messageIds"] == list(texts)
        assert accepted["turnId"] == done["turnId"]

        # 生成提示带“主动发起”说明，且没有伪造一条用户消息。
        assert provider.calls[0][-1]["content"] == PROACTIVE_IDLE_NUDGE
        assert all(message["role"] != "user" for message in provider.calls[0][-1:])

        rows = conversations.recent_messages("char-001", limit=20)
        assert [row.proactive for row in rows[-2:]] == [True, True]
        assert [row.content for row in rows[-2:]] == ["在干嘛呢", "忽然想起你"]
        assert len(provider.calls) == 1

        # 还没回应用户，再扫一次不应再发。
        assert portal.call(service.scan, now) == []
        assert len(provider.calls) == 1
