"""T4-2 记忆存储最小版：原文 append-only + SQLite/关键词相似度兜底。

为什么不是 Chroma（调度已定）：本机 venv 无 ``chromadb``、全局那套缺 ``numpy``，
属大依赖；Demo-1 只需「写一条、召回一条」。本实现把存储面定成设计 §3 的
``MemoryStore``（add / get / recent / search），以后接 Chroma 时只换实现、不动
上层（follow-up 见 ``docs/follow-ups.md`` T4-2）。

硬约束（§C-1 / §C-5）：

- **原文只 INSERT**：本模块不提供 update/delete；重复 id 直接抛
  :class:`MemoryExistsError`，绝不允许覆盖；
- 每条记录带 ``session_id``；``recent`` / ``search`` 必须按 session 过滤，
  默认不跨角色检索；
- 衰减 D/S/E/F 是读取时派生量（T4-3），这里不存、不写回。
"""

from __future__ import annotations

import json
import logging
import re
import sqlite3
import uuid
from dataclasses import dataclass

from memory.db import Database

logger = logging.getLogger(__name__)

#: 记忆类型（设计 §6.1，P0 四类；后续任务可扩）。
MEMORY_TYPES: tuple[str, ...] = ("fact", "event", "emotion", "smalltalk")

#: 来源标记（设计 §6.2；重建/推断结果必须与原文可区分）。
SOURCE_TAGS: tuple[str, ...] = (
    "remembered_fact",
    "reconstructed_detail",
    "inferred_detail",
)

#: 每次被注入上下文，C 的增量 η：C ← C + η·(1−C)
RECALL_C_ETA = 0.15


class MemoryExistsError(ValueError):
    """同一 id 重复写入（原文不可覆盖，调用方应生成新 id）。"""


@dataclass(frozen=True, slots=True)
class MemoryRecord:
    """一条记忆（原文 + 最小元数据）；frozen 保证原文不被就地改写。"""

    id: str
    session_id: str
    content: str
    type: str
    source_tag: str
    created_at: str
    importance: float = 0.5
    reasoning: str | None = None
    feeling: dict[str, float | str] | None = None
    #: 重建/推断条目的来源原条目 id（原文不被替换）
    refs: tuple[str, ...] = ()
    #: 六变量初始值（读取时派生；不回写原文）
    s: float = 0.7
    d0: float = 0.8
    e0: float = 0.6
    c: float = 0.2
    i: float = 0.1
    f0: int = 1
    #: 召回元数据：最近一次被注入上下文的时间、累计注入次数
    last_recalled_at: str | None = None
    recall_count: int = 0

    def __post_init__(self) -> None:
        if not self.id.strip():
            raise ValueError("记忆 id 不能为空")
        if not self.session_id.strip():
            raise ValueError("记忆 session_id 不能为空")
        if not self.content.strip():
            raise ValueError("记忆原文不能为空（原文全量保存）")
        if self.type not in MEMORY_TYPES:
            raise ValueError(f"记忆 type 必须是 {MEMORY_TYPES} 之一")
        if self.source_tag not in SOURCE_TAGS:
            raise ValueError(f"记忆 source_tag 必须是 {SOURCE_TAGS} 之一")
        if not 0.0 <= self.importance <= 1.0:
            raise ValueError("importance 必须在 0–1 之间")
        for name in ("s", "d0", "e0", "c", "i"):
            if not 0.0 <= getattr(self, name) <= 1.0:
                raise ValueError(f"{name} 必须在 0–1 之间")
        if self.f0 < 1:
            raise ValueError("f0 必须 ≥ 1")
        if self.recall_count < 0:
            raise ValueError("recall_count 不能为负数")


def new_memory_id() -> str:
    """生成记忆 id（T4-2 最小实现；后续由存储层统一发号时替换）。"""
    return f"mem-{uuid.uuid4().hex}"


class MemoryStore:
    """SQLite 版最小记忆存储（单 collection 语义：按 session_id 过滤）。"""

    def __init__(self, database: Database) -> None:
        self._database = database

    @property
    def database(self) -> Database:
        """共享同一个状态库（摘要层与证据层用同一份数据库）。"""
        return self._database

    # ------------------------------------------------------------------
    # 写（只追加）
    # ------------------------------------------------------------------

    def add(self, record: MemoryRecord) -> str:
        """追加一条记忆；重复 id 抛 :class:`MemoryExistsError`，不覆盖原文。"""
        connection = self._database.connect()
        try:
            with connection:
                connection.execute(
                    "INSERT INTO memories"
                    "(id, session_id, content, type, source_tag, created_at, importance, "
                    "reasoning, feeling_json, refs_json, s, d0, e0, c, i, f0, "
                    "last_recalled_at, recall_count) "
                    "VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        record.id,
                        record.session_id,
                        record.content,
                        record.type,
                        record.source_tag,
                        record.created_at,
                        record.importance,
                        record.reasoning,
                        json.dumps(record.feeling, ensure_ascii=False)
                        if record.feeling is not None
                        else None,
                        json.dumps(list(record.refs), ensure_ascii=False) if record.refs else None,
                        record.s,
                        record.d0,
                        record.e0,
                        record.c,
                        record.i,
                        record.f0,
                        record.last_recalled_at,
                        record.recall_count,
                    ),
                )
        except sqlite3.IntegrityError as exc:
            raise MemoryExistsError(
                f"记忆 {record.id} 已存在；原文 append-only，不允许覆盖"
            ) from exc
        finally:
            connection.close()
        logger.info(
            "记忆已写入 id=%s sessionId=%s type=%s chars=%d",
            record.id,
            record.session_id,
            record.type,
            len(record.content),
        )
        return record.id

    # ------------------------------------------------------------------
    # 读
    # ------------------------------------------------------------------

    def get(self, memory_id: str) -> MemoryRecord | None:
        """按 id 取一条（不存在返回 ``None``）。"""
        connection = self._database.connect()
        try:
            row = connection.execute("SELECT * FROM memories WHERE id = ?", (memory_id,)).fetchone()
        finally:
            connection.close()
        return _row_to_record(row) if row is not None else None

    def recent(self, session_id: str, limit: int = 20) -> list[MemoryRecord]:
        """同一 session 最近的记忆（新→旧），供上下文 L3 / 调试用。"""
        connection = self._database.connect()
        try:
            rows = connection.execute(
                "SELECT * FROM memories WHERE session_id = ? "
                "ORDER BY created_at DESC, rowid DESC LIMIT ?",
                (session_id, max(0, limit)),
            ).fetchall()
        finally:
            connection.close()
        return [_row_to_record(row) for row in rows]

    def all(self, session_id: str, limit: int = 2000) -> list[MemoryRecord]:
        """同一 session 的记忆（供语义索引同步 / 调试）；按新到旧。"""
        connection = self._database.connect()
        try:
            rows = connection.execute(
                "SELECT * FROM memories WHERE session_id = ? "
                "ORDER BY created_at DESC, rowid DESC LIMIT ?",
                (session_id, max(0, limit)),
            ).fetchall()
        finally:
            connection.close()
        return [_row_to_record(row) for row in rows]

    def delete(self, memory_id: str) -> bool:
        """用户主动删除（管理页/API 二次确认后调用）；不是内容更新，不提供批量/自动删。"""
        connection = self._database.connect()
        try:
            with connection:
                cursor = connection.execute("DELETE FROM memories WHERE id = ?", (memory_id,))
                return cursor.rowcount > 0
        finally:
            connection.close()

    def find_duplicate(self, session_id: str, content: str) -> MemoryRecord | None:
        """写回去重：同 session 内规范化文本完全相同的已有记忆（不改原文）。"""
        normalized = normalize_memory_text(content)
        if not normalized:
            return None
        for record in self.all(session_id):
            if normalize_memory_text(record.content) == normalized:
                return record
        return None

    def search(self, query: str, session_id: str, k: int = 5) -> list[MemoryRecord]:
        """按关键词/字符重叠做简易相似度召回（同一 session 内，score > 0）。"""
        return [record for record, _score_value in self.search_scored(query, session_id, k)]

    def search_scored(
        self, query: str, session_id: str, k: int | None = 5
    ) -> list[tuple[MemoryRecord, float]]:
        """同 :meth:`search`，但把相似度分数一并返回（T4-4 的 Candidate 需要）。"""
        normalized = query.strip().lower()
        if not normalized or (k is not None and k <= 0):
            return []
        connection = self._database.connect()
        try:
            rows = connection.execute(
                "SELECT * FROM memories WHERE session_id = ?", (session_id,)
            ).fetchall()
        finally:
            connection.close()

        scored: list[tuple[MemoryRecord, float]] = []
        for row in rows:
            record = _row_to_record(row)
            score = score_text(normalized, record.content)
            if score > 0:
                scored.append((record, score))
        scored.sort(key=lambda item: (item[1], item[0].created_at), reverse=True)
        return scored if k is None else scored[:k]

    def touch_recall(self, memory_id: str, at_iso: str) -> bool:
        """记一次“被注入上下文”：召回计数、压制时间戳与 C（巩固）增长；不改原文。"""
        connection = self._database.connect()
        try:
            with connection:
                cursor = connection.execute(
                    "UPDATE memories SET recall_count = recall_count + 1, last_recalled_at = ?, "
                    "c = MIN(1.0, c + ? * (1.0 - c)) WHERE id = ?",
                    (at_iso, RECALL_C_ETA, memory_id),
                )
                return cursor.rowcount > 0
        finally:
            connection.close()


def _row_to_record(row: sqlite3.Row) -> MemoryRecord:
    return MemoryRecord(
        id=str(row["id"]),
        session_id=str(row["session_id"]),
        content=str(row["content"]),
        type=str(row["type"]),
        source_tag=str(row["source_tag"]),
        created_at=str(row["created_at"]),
        importance=float(row["importance"]),
        reasoning=str(row["reasoning"]) if row["reasoning"] is not None else None,
        feeling=json.loads(row["feeling_json"]) if row["feeling_json"] else None,
        refs=tuple(json.loads(row["refs_json"])) if row["refs_json"] else (),
        s=float(row["s"]),
        d0=float(row["d0"]),
        e0=float(row["e0"]),
        c=float(row["c"]),
        i=float(row["i"]),
        f0=int(row["f0"]),
        last_recalled_at=row["last_recalled_at"],
        recall_count=int(row["recall_count"]),
    )


def score_text(query: str, content: str) -> float:
    """简易相似度：查询字符覆盖率 + 整句命中加权（够 Demo 召回一条）。"""
    haystack = content.lower()
    chars = {char for char in query if not char.isspace()}
    if not chars:
        return 0.0
    hits = sum(1 for char in chars if char in haystack)
    coverage = hits / len(chars)
    whole = 1.0 if query in haystack else 0.0
    return min(1.0, coverage * 0.6 + whole * 0.4)


_DEDUPE_PUNCT = re.compile(r"[\s。.!！?？,，;；:：、]+")


def normalize_memory_text(text: str) -> str:
    """去重用的规范化：去空白与常见标点、忽略大小写（不用于展示）。"""
    return _DEDUPE_PUNCT.sub("", text).casefold()
