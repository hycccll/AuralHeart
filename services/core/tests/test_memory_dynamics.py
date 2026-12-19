"""记忆动力学：六变量派生、类型半衰期、重要度豁免、R 打分与刚回忆压制。"""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from memory.db import Database
from memory.decay import derive_state
from memory.injection import is_suppressed, suppression_strength
from memory.retrieval import MemoryRetriever, r_score
from memory.store import MemoryRecord, MemoryStore

NOW = datetime(2026, 12, 19, 12, 0, tzinfo=UTC)


def _record(**overrides: object) -> MemoryRecord:
    base = MemoryRecord(
        id="mem-1",
        session_id="char-001",
        content="她说下周三要去面试",
        type="fact",
        source_tag="remembered_fact",
        created_at="2026-12-10T10:00:00+00:00",
        importance=0.5,
        s=0.9,
        d0=0.9,
        e0=0.8,
    )
    return replace(base, **overrides)  # type: ignore[arg-type]


def test_importance_exempts_decay_but_not_suppression() -> None:
    old = (NOW - timedelta(days=365)).isoformat()
    low = _record(importance=0.0, created_at=old)
    high = _record(importance=0.95, created_at=old)

    low_state, high_state = derive_state(low, NOW), derive_state(high, NOW)

    assert high_state.d > low_state.d * 2
    assert high_state.s > low_state.s
    assert high_state.e > low_state.e

    recalled = NOW.isoformat()
    low_recalled = replace(low, last_recalled_at=recalled)
    high_recalled = replace(high, last_recalled_at=recalled)
    assert is_suppressed(low_recalled, NOW) is True
    assert is_suppressed(high_recalled, NOW) is True  # 压制不看重要度


def test_type_specific_half_lives_and_floor_of_one() -> None:
    created = (NOW - timedelta(days=30)).isoformat()
    fact = derive_state(_record(type="fact", created_at=created), NOW)
    smalltalk = derive_state(_record(type="smalltalk", created_at=created), NOW)
    assert fact.d > smalltalk.d

    tiny = derive_state(_record(created_at=created, f0=1), NOW)
    assert tiny.f >= 1


def test_d_slows_with_consolidation_and_accelerates_with_interference() -> None:
    created = (NOW - timedelta(days=100)).isoformat()
    low_c = derive_state(_record(created_at=created, d0=0.9, c=0.0, i=0.0), NOW)
    high_c = derive_state(_record(created_at=created, d0=0.9, c=0.9, i=0.0), NOW)
    high_i = derive_state(_record(created_at=created, d0=0.9, c=0.0, i=0.9), NOW)
    assert high_c.d > low_c.d
    assert high_i.d < low_c.d


def test_suppression_decays_with_type_period_and_release_threshold() -> None:
    recalled = NOW.isoformat()
    fact = _record(type="fact", last_recalled_at=recalled)
    smalltalk = _record(type="smalltalk", last_recalled_at=recalled)

    at_three_days = NOW + timedelta(days=3)
    assert suppression_strength(fact, at_three_days) == pytest.approx(0.6514, abs=1e-3)
    assert is_suppressed(fact, at_three_days) is True
    assert suppression_strength(smalltalk, at_three_days) < 0.6
    assert is_suppressed(smalltalk, at_three_days) is False


def test_r_score_rewards_cue_and_recall_and_penalises_interference() -> None:
    good = r_score(_record(i=0.0), 1.0, NOW)
    bad = r_score(_record(i=1.0), 0.0, NOW)
    recalled = r_score(_record(recall_count=5), 1.0, NOW)
    assert good > bad
    assert recalled >= r_score(_record(recall_count=0), 1.0, NOW)


def test_retriever_returns_relevant_fact_and_filters_unrelated(tmp_path: Path) -> None:
    store = MemoryStore(Database(tmp_path / "mem.db"))
    store.add(_record())
    retriever = MemoryRetriever(store)

    hits = retriever.retrieve("面试", "char-001", k=5, now=NOW)
    assert [hit.id for hit in hits] == ["mem-1"]
    assert hits[0].score >= retriever.weights.threshold
    assert retriever.retrieve("今晚吃什么", "char-001", k=5, now=NOW) == []


def test_mark_injected_suppresses_immediate_repeat_and_keeps_original(tmp_path: Path) -> None:
    store = MemoryStore(Database(tmp_path / "mem.db"))
    original = _record()
    store.add(original)
    retriever = MemoryRetriever(store)

    first = retriever.retrieve("面试", "char-001", k=5, now=NOW)
    assert first
    retriever.mark_injected([hit.id for hit in first], now=NOW)

    loaded = store.get("mem-1")
    assert loaded is not None
    assert loaded.content == original.content
    assert loaded.recall_count == 1
    assert loaded.last_recalled_at is not None
    assert is_suppressed(loaded, NOW) is True
    # 同一轮结束后马上再检索：刚回忆过的被压制，不重复注入。
    assert retriever.retrieve("面试", "char-001", k=5, now=NOW) == []
    # 过了足够久（fact 7 天半衰宽度），压制释放。
    later = NOW + timedelta(days=10)
    assert is_suppressed(loaded, later) is False
    assert retriever.retrieve("面试", "char-001", k=5, now=later)


def test_retrieve_respects_k_after_rescoring(tmp_path: Path) -> None:
    store = MemoryStore(Database(tmp_path / "mem.db"))
    for index in range(7):
        store.add(
            _record(
                id=f"mem-{index}",
                content=f"面试要准备 {index}",
                created_at=(NOW - timedelta(days=index + 1)).isoformat(),
            )
        )
    retriever = MemoryRetriever(store)

    assert len(retriever.retrieve("面试", "char-001", k=3, now=NOW)) <= 3
    assert len(retriever.retrieve("面试", "char-001", k=5, now=NOW)) <= 5


def test_touch_recall_only_changes_meta_and_keeps_original(tmp_path: Path) -> None:
    store = MemoryStore(Database(tmp_path / "mem.db"))
    original = _record()
    store.add(original)
    stamp = NOW.isoformat()

    assert store.touch_recall("mem-1", stamp) is True
    loaded = store.get("mem-1")
    assert loaded is not None
    assert loaded.content == original.content
    assert loaded.recall_count == 1
    assert loaded.last_recalled_at == stamp
    assert store.touch_recall("missing", stamp) is False
