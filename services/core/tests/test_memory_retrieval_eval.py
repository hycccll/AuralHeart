"""记忆检索黄金评测 runner：schema 校验与指标数学（用假 retriever，不依赖真实模型）。"""

from __future__ import annotations

from datetime import datetime

import pytest

from evals.memory_retrieval.runner import (
    GoldenSet,
    evaluate_golden,
    load_golden,
    validate_golden,
)
from memory.retrieval_contract import Candidate


class _FixedRetriever:
    def __init__(self, mapping: dict[str, list[str]]) -> None:
        self.mapping = mapping
        self.calls: list[tuple[str, str, int]] = []

    def retrieve(
        self, query: str, session_id: str, intent: str | None = None, k: int = 5
    ) -> list[Candidate]:
        self.calls.append((query, session_id, k))
        return [
            Candidate(
                id=memory_id,
                content=f"content-{memory_id}",
                type="fact",
                source_tag="remembered_fact",
                created_at="2026-12-01T10:00:00+00:00",
                importance=0.5,
                score=0.6,
            )
            for memory_id in self.mapping.get(query, [])
        ]


def _memory(memory_id: str, session: str = "eval-main") -> dict[str, object]:
    return {
        "id": memory_id,
        "session_id": session,
        "content": f"关于 {memory_id} 的记忆",
        "type": "fact",
        "source_tag": "remembered_fact",
        "created_at": "2026-12-01T10:00:00+00:00",
    }


def _query(qid: str, text: str, expected: list[str], related: list[str], category: str) -> dict:
    return {
        "id": qid,
        "query": text,
        "category": category,
        "session_id": "eval-main",
        "k": 3,
        "expected_ids": expected,
        "related_ids": related,
        "notes": "unit-test",
    }


def _mini() -> GoldenSet:
    return GoldenSet(
        name="mini",
        frozen_now=datetime.fromisoformat("2026-12-21T12:00:00+00:00"),
        memories=(_memory("a"), _memory("b"), _memory("c"), _memory("x")),
        queries=(
            _query("q1", "正例", ["a", "b"], ["c"], "paraphrase"),
            _query("q2", "负例", [], [], "negative"),
        ),
    )


def test_metrics_are_computed_as_expected() -> None:
    retriever = _FixedRetriever({"正例": ["x", "a", "c"], "负例": ["x"]})
    report = evaluate_golden(_mini(), retriever, label="fake")
    rows = {row["id"]: row for row in report["queries"]}
    assert rows["q1"]["recall"] == 0.5
    assert rows["q1"]["hit"] == 1.0
    assert rows["q1"]["full_recall"] == 0.0
    assert rows["q1"]["mrr"] == 0.5
    assert rows["q1"]["false_positive_ids"] == ["x"]
    assert rows["q1"]["latency_ms"] >= 0
    assert rows["q2"]["recall"] is None
    assert rows["q2"]["hit"] is None
    assert rows["q2"]["false_positive_ids"] == ["x"]
    summary = report["summary"]
    assert summary["n_queries"] == 2
    assert summary["n_positive"] == 1
    assert summary["n_negative"] == 1
    assert summary["recall_at_k"] == 0.5
    assert summary["hit_at_k"] == 1.0
    assert summary["full_recall_at_k"] == 0.0
    assert summary["mrr_at_k"] == 0.5
    assert summary["returned_ids_total"] == 4
    assert summary["false_positive_ids_total"] == 2
    assert summary["false_positive_rate"] == 0.5
    assert summary["negative_any_return_rate"] == 1.0
    assert summary["by_category"]["negative"]["n"] == 1
    assert retriever.calls[0] == ("正例", "eval-main", 3)


def test_validate_rejects_unknown_expected_id() -> None:
    data = {
        "name": "bad",
        "frozen_now": "2026-12-21T12:00:00+00:00",
        "memories": [_memory("a")],
        "queries": [_query("q1", "x", ["missing"], [], "exact")],
    }
    with pytest.raises(ValueError, match="不存在的 memory id"):
        validate_golden(data)


def test_validate_rejects_expected_from_other_session() -> None:
    data = {
        "name": "bad",
        "frozen_now": "2026-12-21T12:00:00+00:00",
        "memories": [_memory("a", session="eval-other")],
        "queries": [_query("q1", "x", ["a"], [], "isolation")],
    }
    with pytest.raises(ValueError, match="不在 query 的 session"):
        validate_golden(data)


def test_validate_rejects_duplicate_ids_and_overlap() -> None:
    with pytest.raises(ValueError, match="重复 memory id"):
        validate_golden(
            {
                "frozen_now": "2026-12-21T12:00:00+00:00",
                "memories": [_memory("a"), _memory("a")],
                "queries": [_query("q1", "x", [], [], "negative")],
            }
        )
    with pytest.raises(ValueError, match="不应重叠"):
        validate_golden(
            {
                "frozen_now": "2026-12-21T12:00:00+00:00",
                "memories": [_memory("a")],
                "queries": [_query("q1", "x", ["a"], ["a"], "exact")],
            }
        )


def test_golden_v1_is_valid_and_has_expected_shape() -> None:
    dataset = load_golden()
    assert dataset.name
    assert len(dataset.queries) == 40
    assert len(dataset.memories) >= 30
    ids = [str(query["id"]) for query in dataset.queries]
    assert len(ids) == len(set(ids))
    categories = {str(query["category"]): 0 for query in dataset.queries}
    for query in dataset.queries:
        categories[str(query["category"])] += 1
    assert categories == {
        "exact": 6,
        "paraphrase": 12,
        "temporal": 6,
        "emotion": 5,
        "multi": 3,
        "negative": 5,
        "isolation": 3,
    }
