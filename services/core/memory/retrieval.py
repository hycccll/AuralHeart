"""T4-4 检索桩：固定接口 ``retrieve(query, session_id, intent, k) -> list[Candidate]``。

实现复用 :class:`memory.store.MemoryStore` 的 SQLite + 字符重叠打分，够 Demo-1
「同一个 session 能召回刚写入的记忆、不同 session 不召回」。``intent`` 预留给
T3-2 的配额权重与 T3-1 意图分类，P0 不参与打分。

后续接 Chroma / owner rerank 时只替换 :class:`MemoryRetriever` 实现，调用方
（``session.chat``）不动。
"""

from __future__ import annotations

from dataclasses import dataclass

from memory.store import MemoryStore

#: 意图分类（T3-1）落地前用的默认值；不加分类器、不猜意图。
DEFAULT_INTENT = "其他"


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


class MemoryRetriever:
    """检索适配器（当前为本地兜底实现）。"""

    def __init__(self, store: MemoryStore) -> None:
        self._store = store

    def retrieve(
        self,
        query: str,
        session_id: str,
        intent: str | None = None,
        k: int = 5,
    ) -> list[Candidate]:
        """同一 ``session_id`` 内按相似度降序召回最多 ``k`` 条。"""
        return [
            Candidate(
                id=record.id,
                content=record.content,
                type=record.type,
                source_tag=record.source_tag,
                created_at=record.created_at,
                importance=record.importance,
                score=score,
            )
            for record, score in self._store.search_scored(query, session_id, k)
        ]
