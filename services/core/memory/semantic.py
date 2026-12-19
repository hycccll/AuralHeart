"""Chroma 语义索引（可选增强）：原文仍在 SQLite，Chroma 只存向量/同步元数据。

- 延迟初始化；没有 chromadb/模型缓存时返回空结果，检索器会退回关键词 Cue；
- 使用本地 BGE-small-zh-v1.5（手动 onnxruntime CLS 池化）算中文向量，按 session_id 过滤查询；
- 同步：对给定记录中尚未进 Chroma 的 id 做 upsert（原文 append-only，id 不复用）。
"""

from __future__ import annotations

import logging
from collections.abc import Sequence
from pathlib import Path
from typing import Any, Protocol

from memory.embedding import BgeSmallZhEmbedder
from memory.store import MemoryRecord

logger = logging.getLogger(__name__)


class SemanticIndexLike(Protocol):
    def sync(self, records: Sequence[MemoryRecord]) -> None: ...

    def query(self, query: str, session_id: str, n_results: int = 20) -> dict[str, float]: ...


class ChromaSemanticIndex:
    """Chroma PersistentClient 的薄封装；失败不抛，静默降级为关键词检索。"""

    def __init__(
        self,
        path: str | Path,
        *,
        collection_name: str = "memories_bge_small_zh_v15",
        embedder: Any | None = None,
    ) -> None:
        self.path = str(path)
        self.collection_name = collection_name
        self._embedder = embedder
        self._collection: Any = None
        self._known: set[str] = set()
        self._unavailable = False
        self._warned = False

    def _ensure(self) -> Any:
        if self._collection is not None:
            return self._collection
        if self._unavailable:
            return None
        if self._embedder is None:
            try:
                self._embedder = BgeSmallZhEmbedder()
            except Exception:
                self._unavailable = True
                logger.warning("BGE-small-zh 本地模型不可用，语义检索退回关键词")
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
                name=self.collection_name,
                metadata={"hnsw:space": "cosine"},
                embedding_function=None,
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
        embedder = self._embedder
        if embedder is None:
            return
        fresh = [record for record in records if record.id not in self._known]
        if not fresh:
            return
        try:
            embeddings = embedder.embed([record.content for record in fresh])
            collection.upsert(
                ids=[record.id for record in fresh],
                embeddings=embeddings,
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
        embedder = self._embedder
        if embedder is None:
            return {}
        try:
            count = int(collection.count())
            if count <= 0:
                return {}
            query_vector = embedder.embed([query])[0]
            result = collection.query(
                query_embeddings=[query_vector],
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
