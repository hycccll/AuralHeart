"""Chroma 语义索引（可选增强）：原文仍在 SQLite，Chroma 只存向量/同步元数据。

- 延迟初始化；没有 chromadb/模型缓存时返回空结果，检索器会退回关键词 Cue；
- 使用 Chroma 默认 ONNX embedding（all-MiniLM-L6-v2），按 session_id 过滤查询；
- 同步：对给定记录中尚未进 Chroma 的 id 做 upsert（原文 append-only，id 不复用）。
"""

from __future__ import annotations

import logging
from collections.abc import Sequence
from pathlib import Path
from typing import Any, Protocol

from memory.store import MemoryRecord

logger = logging.getLogger(__name__)


class SemanticIndexLike(Protocol):
    def sync(self, records: Sequence[MemoryRecord]) -> None: ...

    def query(self, query: str, session_id: str, n_results: int = 20) -> dict[str, float]: ...


class ChromaSemanticIndex:
    """Chroma PersistentClient 的薄封装；失败不抛，静默降级为关键词检索。"""

    def __init__(self, path: str | Path, *, collection_name: str = "memories") -> None:
        self.path = str(path)
        self.collection_name = collection_name
        self._collection: Any = None
        self._known: set[str] = set()
        self._unavailable = False
        self._warned = False

    def _ensure(self) -> Any:
        if self._collection is not None:
            return self._collection
        if self._unavailable:
            return None
        try:
            import chromadb
            from chromadb.config import Settings
        except Exception:
            self._unavailable = True
            logger.warning("chromadb 不可用，语义检索退回关键词")
            return None
        try:
            client = chromadb.PersistentClient(
                path=self.path, settings=Settings(anonymized_telemetry=False)
            )
            collection = client.get_or_create_collection(
                name=self.collection_name, metadata={"hnsw:space": "cosine"}
            )
            existing = collection.get(include=[])
            self._known = set(existing.get("ids", []))
            self._collection = collection
        except Exception:
            self._unavailable = True
            logger.exception("Chroma 初始化失败，语义检索退回关键词")
            return None
        return self._collection

    def sync(self, records: Sequence[MemoryRecord]) -> None:
        collection = self._ensure()
        if collection is None:
            return
        fresh = [record for record in records if record.id not in self._known]
        if not fresh:
            return
        try:
            collection.upsert(
                ids=[record.id for record in fresh],
                documents=[record.content for record in fresh],
                metadatas=[
                    {
                        "session_id": record.session_id,
                        "type": record.type,
                        "created_at": record.created_at,
                    }
                    for record in fresh
                ],
            )
            self._known.update(record.id for record in fresh)
        except Exception:
            if not self._warned:
                self._warned = True
                logger.exception("Chroma 同步失败（本轮继续用关键词检索）")

    def query(self, query: str, session_id: str, n_results: int = 20) -> dict[str, float]:
        collection = self._ensure()
        if collection is None or not query.strip():
            return {}
        try:
            count = int(collection.count())
            if count <= 0:
                return {}
            result = collection.query(
                query_texts=[query],
                n_results=min(max(1, n_results), count),
                where={"session_id": session_id},
            )
        except Exception:
            if not self._warned:
                self._warned = True
                logger.exception("Chroma 查询失败（本轮继续用关键词检索）")
            return {}
        ids = (result.get("ids") or [[]])[0]
        distances = (result.get("distances") or [[]])[0]
        scores: dict[str, float] = {}
        for memory_id, distance in zip(ids, distances, strict=False):
            scores[str(memory_id)] = max(0.0, min(1.0, 1.0 - float(distance)))
        return scores
