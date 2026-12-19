"""记忆检索：类型化衰减 + R 打分 + 压制 + 阈值/条数上限。

R = σ(w1·S + w2·E + w3·Cue + w4·Recency + w5·Recall − w6·I + bias)
有效分 = R × (1−s) × 来源权重；s>0.6 的刚回忆记忆直接不返回。
原始 query 匹配仍是本地字符重叠（Cue），语义向量检索待接 Chroma（阶段 1 后续）。
"""

from __future__ import annotations

import logging
import math
from dataclasses import dataclass
from datetime import UTC, datetime

from memory.decay import age_days, derive_state
from memory.injection import is_suppressed, suppression_multiplier
from memory.semantic import SemanticIndexLike
from memory.store import MemoryRecord, MemoryStore

logger = logging.getLogger(__name__)

#: 意图分类（T3-1）落地前用的默认值；不加分类器、不猜意图。
DEFAULT_INTENT = "其他"
DEFAULT_TOP_K = 5


@dataclass(frozen=True, slots=True)
class RetrievalWeights:
    """设计 §6.3 的可替换权重；先给一组保守默认值（后续可配）。"""

    w1: float = 0.25  # S
    w2: float = 0.20  # E
    w3: float = 0.35  # Cue（当前 query 相似度）
    w4: float = 0.10  # Recency
    w5: float = 0.10  # Recall（累计召回）
    w6: float = 0.15  # I
    bias: float = -0.25
    threshold: float = 0.45
    #: 语义相似度低于此值不贡献 Cue；按本地 BGE-small-zh 的余弦分布校准
    semantic_floor: float = 0.45


DEFAULT_WEIGHTS = RetrievalWeights()
SOURCE_WEIGHTS: dict[str, float] = {
    "remembered_fact": 1.0,
    "reconstructed_detail": 0.8,
    "inferred_detail": 0.65,
}


@dataclass(frozen=True, slots=True)
class Candidate:
    """一条检索候选（B7 上下文装配按 score/来源渲染）。"""

    id: str
    content: str
    type: str
    source_tag: str
    created_at: str
    importance: float
    score: float
    #: 读取时派生的细节可回忆度；低于重建阈值时在装配前尝试重建。
    detail: float = 1.0
    refs: tuple[str, ...] = ()


def r_score(
    record: MemoryRecord,
    cue: float,
    now: datetime,
    *,
    weights: RetrievalWeights = DEFAULT_WEIGHTS,
) -> float:
    """设计 §6.3 的 R 打分（独立成函数便于单测）。"""
    state = derive_state(record, now)
    recency = math.exp(-age_days(record.created_at, now) / 30.0)
    recall = min(1.0, record.recall_count / 5.0)
    z = (
        weights.w1 * state.s
        + weights.w2 * state.e
        + weights.w3 * cue
        + weights.w4 * recency
        + weights.w5 * recall
        - weights.w6 * record.i
        + weights.bias
    )
    return 1.0 / (1.0 + math.exp(-z))


class MemoryRetriever:
    """检索适配器：先按 Cue 粗召回同 session 记忆，再按 R/压制/来源重排。"""

    def __init__(
        self,
        store: MemoryStore,
        *,
        weights: RetrievalWeights = DEFAULT_WEIGHTS,
        semantic: SemanticIndexLike | None = None,
    ) -> None:
        self._store = store
        self.weights = weights
        self.semantic = semantic

    def retrieve(
        self,
        query: str,
        session_id: str,
        intent: str | None = None,
        k: int = DEFAULT_TOP_K,
        *,
        now: datetime | None = None,
        bypass_suppression: bool = False,
    ) -> list[Candidate]:
        """同一 ``session_id`` 内打分、过滤（压制/阈值）并取前 ``k`` 条。"""
        if not query.strip() or k <= 0:
            return []
        current = now or datetime.now(UTC)
        scored = self._store.search_scored(query, session_id, k=None)
        records: dict[str, MemoryRecord] = {record.id: record for record, _cue in scored}
        keyword_scores = {record.id: cue for record, cue in scored}
        semantic_scores: dict[str, float] = {}
        if self.semantic is not None:
            try:
                all_records = self._store.all(session_id)
                self.semantic.sync(all_records)
                semantic_scores = self.semantic.query(query, session_id, n_results=max(20, k * 4))
                for record in all_records:
                    records.setdefault(record.id, record)
            except Exception:
                logger.warning("语义检索失败，本轮退回关键词 Cue", exc_info=True)
        results: list[Candidate] = []
        for record in records.values():
            raw_semantic = semantic_scores.get(record.id, 0.0)
            semantic_cue = max(
                0.0,
                (raw_semantic - self.weights.semantic_floor) / (1.0 - self.weights.semantic_floor),
            )
            cue = max(keyword_scores.get(record.id, 0.0), semantic_cue)
            if cue <= 0:
                continue
            if not bypass_suppression and is_suppressed(record, current):
                continue
            score = (
                r_score(record, cue, current, weights=self.weights)
                * (1.0 if bypass_suppression else suppression_multiplier(record, current))
                * SOURCE_WEIGHTS.get(record.source_tag, 0.5)
            )
            if score < self.weights.threshold:
                continue
            results.append(
                Candidate(
                    id=record.id,
                    content=record.content,
                    type=record.type,
                    source_tag=record.source_tag,
                    created_at=record.created_at,
                    importance=record.importance,
                    score=score,
                    detail=derive_state(record, current).d,
                    refs=record.refs,
                )
            )
        results.sort(key=lambda candidate: (candidate.score, candidate.created_at), reverse=True)
        return results[:k]

    def get_record(self, memory_id: str) -> MemoryRecord | None:
        """按 id 取原记录（重建时用；不改原文）。"""
        return self._store.get(memory_id)

    def mark_injected(self, memory_ids: list[str], now: datetime | None = None) -> None:
        """这些候选真的进了上下文：记一次召回（触发压制、Recall 项上升）。"""
        stamp = (now or datetime.now(UTC)).isoformat(timespec="seconds")
        for memory_id in memory_ids:
            self._store.touch_recall(memory_id, stamp)
