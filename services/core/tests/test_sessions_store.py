"""T3-3 会话/消息最小存储测试：追加、时间顺序、session 隔离、重启不丢。

运行（在 services/core 下）::

    uv run pytest -q tests/test_sessions_store.py
"""

from __future__ import annotations

from pathlib import Path

import pytest

from memory.db import Database
from memory.sessions import ConversationStore


def _store(tmp_path: Path) -> ConversationStore:
    return ConversationStore(Database(tmp_path / "chat.db"))


def test_add_and_recent_roundtrip(tmp_path: Path) -> None:
    store = _store(tmp_path)
    user_id = store.add_message("char-001", "user", "第一句")
    assistant_id = store.add_message(
        "char-001", "assistant", "第一句的回复", message_id="msg-assistant-1"
    )

    rows = store.recent_messages("char-001")

    assert [row.role for row in rows] == ["user", "assistant"]
    assert [row.content for row in rows] == ["第一句", "第一句的回复"]
    assert rows[0].id == user_id
    assert rows[1].id == "msg-assistant-1"
    assert assistant_id == "msg-assistant-1"
    assert all(row.session_id == "char-001" for row in rows)


def test_recent_respects_limit_and_returns_chronological(tmp_path: Path) -> None:
    store = _store(tmp_path)
    for index in range(5):
        store.add_message("char-001", "user", f"消息{index}")

    rows = store.recent_messages("char-001", limit=2)

    assert [row.content for row in rows] == ["消息3", "消息4"]


def test_recent_does_not_cross_sessions(tmp_path: Path) -> None:
    store = _store(tmp_path)
    store.add_message("char-001", "user", "A 的话")
    store.add_message("char-002", "user", "B 的话")

    assert [row.content for row in store.recent_messages("char-001")] == ["A 的话"]
    assert [row.content for row in store.recent_messages("char-002")] == ["B 的话"]


def test_data_survives_restart(tmp_path: Path) -> None:
    store = _store(tmp_path)
    store.add_message("char-001", "user", "重启前")

    restarted = _store(tmp_path)

    assert [row.content for row in restarted.recent_messages("char-001")] == ["重启前"]


def test_invalid_role_or_empty_content_is_rejected(tmp_path: Path) -> None:
    store = _store(tmp_path)

    with pytest.raises(ValueError):
        store.add_message("char-001", "system", "系统提示不进 messages 表")
    with pytest.raises(ValueError):
        store.add_message("char-001", "user", "   ")
    with pytest.raises(ValueError):
        store.ensure_session("   ")
