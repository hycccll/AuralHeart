"""语义 Cue 融合：高置信语义可补关键词盲区；低语义/异常时退回关键词。"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path

from memory.db import Database
from memory.retrieval import MemoryRetriever
from memory.store import MemoryRecord, MemoryStore

NOW = datetime(2026, 12, 19, 12, 0, tzinfo=UTC)


class _FakeSemantic:
    def __init__(self, scores: dict[str, float], *, boom: bool = False) -> None:
        self.scores = scores
        self.boom = boom
        self.synced: Sequence[MemoryRecord] = []

    def sync(self, records: Sequence[MemoryRecord]) -> None:
        self.synced = records
        if self.boom:
            raise RuntimeError("vector down")

    def query(self, query: str, session_id: str, n_results: int = 20) -> dict[str, float]:
        if self.boom:
            raise RuntimeError("vector down")
        return dict(self.scores)


def _store(tmp_path: Path) -> MemoryStore:
    store = MemoryStore(Database(tmp_path / "mem.db"))
    store.add(
        MemoryRecord(
            id="mem-1",
            session_id="s1",
            content="周末去爬山看日出",
            type="event",
            source_tag="remembered_fact",
            created_at=NOW.isoformat(),
            importance=0.6,
        )
    )
    return store


def test_high_confidence_semantic_recalls_keyword_miss(tmp_path: Path) -> None:
    store = _store(tmp_path)
    semantic = _FakeSemantic({"mem-1": 0.95})
    retriever = MemoryRetriever(store, semantic=semantic)

    # “户外运动计划”与“周末去爬山看日出”没有可用的字面重叠。
    hits = retriever.retrieve("户外运动计划", "s1", k=5, now=NOW)

    assert [hit.id for hit in hits] == ["mem-1"]
    assert semantic.synced and semantic.synced[0].id == "mem-1"


def test_low_semantic_similarity_is_ignored_noise(tmp_path: Path) -> None:
    store = _store(tmp_path)
    retriever = MemoryRetriever(store, semantic=_FakeSemantic({"mem-1": 0.30}))

    assert retriever.retrieve("户外运动计划", "s1", k=5, now=NOW) == []


def test_semantic_failure_falls_back_to_keyword_retrieval(tmp_path: Path) -> None:
    store = _store(tmp_path)
    retriever = MemoryRetriever(store, semantic=_FakeSemantic({}, boom=True))

    hits = retriever.retrieve("爬山", "s1", k=5, now=NOW)

    assert [hit.id for hit in hits] == ["mem-1"]


def test_semantic_index_is_filtered_by_session_via_store_records(tmp_path: Path) -> None:
    store = _store(tmp_path)
    store.add(
        MemoryRecord(
            id="mem-other",
            session_id="other",
            content="别人的记忆：喜欢冲浪",
            type="fact",
            source_tag="remembered_fact",
            created_at=NOW.isoformat(),
            importance=0.6,
        )
    )
    retriever = MemoryRetriever(store, semantic=_FakeSemantic({"mem-1": 0.95, "mem-other": 0.95}))

    hits = retriever.retrieve("户外运动计划", "s1", k=5, now=NOW)

    assert [hit.id for hit in hits] == ["mem-1"]
