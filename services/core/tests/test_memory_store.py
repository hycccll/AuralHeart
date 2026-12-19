"""T4-2 记忆存储测试：原文 append-only、写读一致、重启不丢、session 隔离。

运行（在 services/core 下）::

    uv run pytest -q tests/test_memory_store.py
"""

from __future__ import annotations

from dataclasses import FrozenInstanceError
from pathlib import Path

import pytest

from memory.db import Database
from memory.store import MemoryExistsError, MemoryRecord, MemoryStore, new_memory_id


def _store(tmp_path: Path) -> MemoryStore:
    return MemoryStore(Database(tmp_path / "memories.db"))


def _record(**overrides: object) -> MemoryRecord:
    values: dict[str, object] = {
        "id": "mem-1",
        "session_id": "char-001",
        "content": "她说下周三要去面试",
        "type": "fact",
        "source_tag": "remembered_fact",
        "created_at": "2026-12-10T10:00:00+00:00",
        "importance": 0.8,
    }
    values.update(overrides)
    return MemoryRecord(**values)  # type: ignore[arg-type]


# ---------------------------------------------------------------------------
# 写读一致 / 原文不可变
# ---------------------------------------------------------------------------


def test_add_get_roundtrip_preserves_content_and_metadata(tmp_path: Path) -> None:
    store = _store(tmp_path)
    record = _record()

    assert store.add(record) == "mem-1"
    loaded = store.get("mem-1")

    assert loaded == record
    assert loaded.content == "她说下周三要去面试"
    assert loaded.session_id == "char-001"
    assert loaded.type == "fact"
    assert loaded.source_tag == "remembered_fact"
    assert loaded.importance == 0.8


def test_duplicate_id_is_rejected_and_original_unchanged(tmp_path: Path) -> None:
    store = _store(tmp_path)
    store.add(_record())

    with pytest.raises(MemoryExistsError):
        store.add(_record(content="试图覆盖原文", importance=0.1))

    original = store.get("mem-1")
    assert original is not None
    assert original.content == "她说下周三要去面试"


def test_store_has_no_update_api_but_user_delete_exists() -> None:
    # 原文不可覆盖：不提供 update；删除只给管理页的用户主动操作（需二次确认）。
    assert not hasattr(MemoryStore, "update")
    assert hasattr(MemoryStore, "delete")


def test_delete_removes_only_requested_memory(tmp_path: Path) -> None:
    store = _store(tmp_path)
    store.add(_record(id="mem-1"))
    store.add(_record(id="mem-2"))

    assert store.delete("mem-1") is True
    assert store.delete("mem-1") is False
    assert store.get("mem-1") is None
    assert store.get("mem-2") is not None


def test_record_is_immutable() -> None:
    record = _record()

    with pytest.raises(FrozenInstanceError):
        record.content = "改掉"  # type: ignore[misc]


def test_invalid_record_fields_are_rejected() -> None:
    with pytest.raises(ValueError):
        _record(content="   ")
    with pytest.raises(ValueError):
        _record(session_id="")
    with pytest.raises(ValueError):
        _record(importance=1.5)
    with pytest.raises(ValueError):
        _record(type="diary")
    with pytest.raises(ValueError):
        _record(source_tag="made_up")


# ---------------------------------------------------------------------------
# 最近读取 / session 隔离
# ---------------------------------------------------------------------------


def test_recent_orders_newest_first_and_respects_limit(tmp_path: Path) -> None:
    store = _store(tmp_path)
    store.add(_record(id="mem-old", created_at="2026-12-01T10:00:00+00:00"))
    store.add(_record(id="mem-new", created_at="2026-12-11T10:00:00+00:00"))

    recent = store.recent("char-001", limit=1)

    assert [record.id for record in recent] == ["mem-new"]
    assert [record.id for record in store.recent("char-001")] == ["mem-new", "mem-old"]


def test_recent_does_not_cross_sessions(tmp_path: Path) -> None:
    store = _store(tmp_path)
    store.add(_record(id="mem-a", session_id="char-001"))
    store.add(_record(id="mem-b", session_id="char-002"))

    assert [record.id for record in store.recent("char-001")] == ["mem-a"]
    assert [record.id for record in store.recent("char-002")] == ["mem-b"]


# ---------------------------------------------------------------------------
# 相似度召回（B6 检索桩直接复用）
# ---------------------------------------------------------------------------


def test_search_recalls_just_written_memory(tmp_path: Path) -> None:
    store = _store(tmp_path)
    store.add(_record(id="mem-interview", content="她说下周三要去面试"))
    store.add(_record(id="mem-dinner", content="晚上一起吃了火锅"))

    hits = store.search("面试", "char-001", k=3)

    assert [record.id for record in hits] == ["mem-interview"]


def test_search_does_not_cross_sessions(tmp_path: Path) -> None:
    store = _store(tmp_path)
    store.add(_record(id="mem-other", session_id="char-002", content="她说下周三要去面试"))

    assert store.search("面试", "char-001", k=3) == []


def test_empty_query_returns_no_hits(tmp_path: Path) -> None:
    store = _store(tmp_path)
    store.add(_record())

    assert store.search("   ", "char-001") == []


# ---------------------------------------------------------------------------
# 重启不丢
# ---------------------------------------------------------------------------


def test_data_survives_restart(tmp_path: Path) -> None:
    _store(tmp_path).add(_record())

    restarted = _store(tmp_path)
    loaded = restarted.get("mem-1")

    assert loaded is not None
    assert loaded.content == "她说下周三要去面试"
    assert [record.id for record in restarted.search("面试", "char-001")] == ["mem-1"]


def test_new_memory_id_is_unique() -> None:
    assert new_memory_id() != new_memory_id()


def test_find_duplicate_normalizes_whitespace(tmp_path: Path) -> None:
    store = _store(tmp_path)
    store.add(_record(id="mem-origin"))

    found = store.find_duplicate("char-001", "  她说 下周三要去面试。 ")

    assert found is not None
    assert found.id == "mem-origin"
    assert store.find_duplicate("char-001", "完全不同的内容") is None
    assert store.find_duplicate("char-002", "她说下周三要去面试") is None


def test_refs_roundtrip_and_recall_grows_consolidation(tmp_path: Path) -> None:
    store = _store(tmp_path)
    original = _record(refs=("mem-source-a", "mem-source-b"))
    store.add(original)
    loaded = store.get("mem-1")
    assert loaded is not None
    assert loaded.refs == ("mem-source-a", "mem-source-b")

    before_c = loaded.c
    assert store.touch_recall("mem-1", "2026-12-19T12:00:00+00:00") is True
    recalled = store.get("mem-1")
    assert recalled is not None
    assert recalled.recall_count == 1
    assert recalled.c == pytest.approx(before_c + 0.15 * (1.0 - before_c))
