"""T3-3 最小会话存储：``sessions`` / ``messages`` 两张表。

只服务 L4「最近 N 轮对话」：会话 id、角色、原文、时间；不存 reasoning/feeling/
token 等 P1 字段。读写同步（毫秒级），由调用方决定是否放到线程池。
"""

from __future__ import annotations

import sqlite3
import uuid
from dataclasses import dataclass

from memory.db import Database, utc_now_iso

#: 只存对话双方；系统提示/记忆不进 messages 表（每次装配现拼）。
ROLES: tuple[str, ...] = ("user", "assistant")


@dataclass(frozen=True, slots=True)
class MessageRow:
    """messages 表的一行（按时间正序读出时使用）。"""

    id: str
    session_id: str
    role: str
    content: str
    created_at: str
    turn_id: str | None = None
    proactive: bool = False


@dataclass(frozen=True, slots=True)
class HistoryPage:
    messages: list[MessageRow]
    has_more: bool
    next_cursor: int | None


class ConversationStore:
    """最小会话/消息读写。"""

    def __init__(self, database: Database) -> None:
        self._database = database

    def ensure_session(self, session_id: str) -> None:
        """登记会话（幂等）；P0 单会话，session_id 即角色 id。"""
        if not session_id.strip():
            raise ValueError("session_id 不能为空")
        connection = self._database.connect()
        try:
            with connection:
                connection.execute(
                    "INSERT OR IGNORE INTO sessions(id, created_at) VALUES(?, ?)",
                    (session_id, utc_now_iso()),
                )
        finally:
            connection.close()

    def add_message(
        self,
        session_id: str,
        role: str,
        content: str,
        *,
        message_id: str | None = None,
        turn_id: str | None = None,
        proactive: bool = False,
        created_at: str | None = None,
    ) -> str:
        """追加一条消息并返回 id；角色只允许 user/assistant，原文不能为空。"""
        if role not in ROLES:
            raise ValueError(f"role 必须是 {ROLES} 之一")
        if not content.strip():
            raise ValueError("消息原文不能为空")
        self.ensure_session(session_id)
        message_id = message_id or f"msg-{uuid.uuid4().hex}"
        connection = self._database.connect()
        try:
            with connection:
                connection.execute(
                    "INSERT INTO messages"
                    "(id, session_id, role, content, created_at, turn_id, proactive) "
                    "VALUES(?, ?, ?, ?, ?, ?, ?)",
                    (
                        message_id,
                        session_id,
                        role,
                        content,
                        created_at or utc_now_iso(),
                        turn_id,
                        1 if proactive else 0,
                    ),
                )
        finally:
            connection.close()
        return message_id

    def recent_messages(
        self,
        session_id: str,
        limit: int = 10,
        *,
        exclude_turn_id: str | None = None,
    ) -> list[MessageRow]:
        """最近 ``limit`` 条消息，按时间正序返回（旧→新，便于直接拼进 prompt）。"""
        if limit <= 0:
            return []
        connection = self._database.connect()
        try:
            query = "SELECT * FROM messages WHERE session_id = ?"
            params: list[object] = [session_id]
            if exclude_turn_id is not None:
                query += " AND (turn_id IS NULL OR turn_id != ?)"
                params.append(exclude_turn_id)
            query += " ORDER BY created_at DESC, rowid DESC LIMIT ?"
            params.append(limit)
            rows = connection.execute(query, params).fetchall()
        finally:
            connection.close()
        return [_row_to_message(row) for row in reversed(rows)]

    def all_messages(
        self, session_id: str, *, exclude_turn_id: str | None = None
    ) -> list[MessageRow]:
        """该 session 的全部原文消息（旧→新）；供原文检索 / 后续历史分页。"""
        query = "SELECT * FROM messages WHERE session_id = ?"
        params: list[object] = [session_id]
        if exclude_turn_id is not None:
            query += " AND (turn_id IS NULL OR turn_id != ?)"
            params.append(exclude_turn_id)
        query += " ORDER BY created_at ASC, rowid ASC"
        connection = self._database.connect()
        try:
            rows = connection.execute(query, params).fetchall()
        finally:
            connection.close()
        return [_row_to_message(row) for row in rows]

    def ensure_transcript_index(self) -> None:
        """让 messages_fts 与 messages 对齐（旧库第一次查时重建一次）。"""
        connection = self._database.connect()
        try:
            message_count = int(connection.execute("SELECT COUNT(*) FROM messages").fetchone()[0])
            indexed_count = int(
                connection.execute("SELECT COUNT(*) FROM messages_fts").fetchone()[0]
            )
            if indexed_count != message_count:
                with connection:
                    connection.execute("DELETE FROM messages_fts")
                    connection.execute(
                        "INSERT INTO messages_fts(rowid, content) "
                        "SELECT rowid, content FROM messages"
                    )
        finally:
            connection.close()

    def search_message_ids_fts(
        self,
        session_id: str,
        match_expr: str,
        *,
        exclude_turn_id: str | None = None,
        limit: int = 200,
    ) -> list[str]:
        """FTS5 候选消息 id（按 bm25 相关度）；只返回 id，不在这里载入原文。"""
        query = (
            "SELECT m.id AS id FROM messages_fts "
            "JOIN messages m ON m.rowid = messages_fts.rowid "
            "WHERE messages_fts MATCH ? AND m.session_id = ?"
        )
        params: list[object] = [match_expr, session_id]
        if exclude_turn_id is not None:
            query += " AND (m.turn_id IS NULL OR m.turn_id != ?)"
            params.append(exclude_turn_id)
        query += " ORDER BY bm25(messages_fts) LIMIT ?"
        params.append(max(1, limit))
        connection = self._database.connect()
        try:
            rows = connection.execute(query, params).fetchall()
        finally:
            connection.close()
        return [str(row["id"]) for row in rows]

    def messages_by_ids(self, message_ids: list[str]) -> list[MessageRow]:
        if not message_ids:
            return []
        placeholders = ",".join("?" for _ in message_ids)
        connection = self._database.connect()
        try:
            rows = connection.execute(
                f"SELECT * FROM messages WHERE id IN ({placeholders}) "
                "ORDER BY created_at ASC, rowid ASC",
                tuple(message_ids),
            ).fetchall()
        finally:
            connection.close()
        return [_row_to_message(row) for row in rows]

    def messages_for_turns(self, session_id: str, turn_ids: list[str]) -> list[MessageRow]:
        """按 turn id 取整轮原文（回表用；最多 3 轮，避免 variables 过多）。"""
        if not turn_ids:
            return []
        placeholders = ",".join("?" for _ in turn_ids)
        connection = self._database.connect()
        try:
            rows = connection.execute(
                f"SELECT * FROM messages WHERE session_id = ? "
                f"AND turn_id IN ({placeholders}) ORDER BY created_at ASC, rowid ASC",
                (session_id, *turn_ids),
            ).fetchall()
        finally:
            connection.close()
        return [_row_to_message(row) for row in rows]

    def latest_message(self, session_id: str) -> MessageRow | None:
        """最近一条消息（不分角色）；没有则 None。"""
        connection = self._database.connect()
        try:
            row = connection.execute(
                "SELECT * FROM messages WHERE session_id = ? "
                "ORDER BY created_at DESC, rowid DESC LIMIT 1",
                (session_id,),
            ).fetchone()
        finally:
            connection.close()
        return _row_to_message(row) if row is not None else None

    def history_page(
        self,
        session_id: str,
        *,
        limit_turns: int = 12,
        before_rowid: int | None = None,
    ) -> HistoryPage:
        """按 turn 倒序取最近 N 轮（旧→新返回），游标取页内最早消息 rowid。

        turn 内消息不会被分页切开；turn_id 为空的旧消息按单条视作一轮。
        """
        limit_turns = max(1, min(limit_turns, 50))
        connection = self._database.connect()
        try:
            key_sql = (
                "CASE WHEN turn_id IS NULL OR turn_id = '' THEN 'message:' || id ELSE turn_id END"
            )
            where = "session_id = ?"
            params: list[object] = [session_id]
            if before_rowid is not None:
                where += " AND rowid < ?"
                params.append(before_rowid)
            rows = connection.execute(
                f"SELECT {key_sql} AS turn_key, MAX(rowid) AS last_rowid "
                f"FROM messages WHERE {where} GROUP BY turn_key "
                "ORDER BY last_rowid DESC LIMIT ?",
                (*params, limit_turns + 1),
            ).fetchall()
            has_more = len(rows) > limit_turns
            page_keys = [str(row["turn_key"]) for row in rows[:limit_turns]]
            if not page_keys:
                return HistoryPage(messages=[], has_more=False, next_cursor=None)
            normal = [key for key in page_keys if not key.startswith("message:")]
            standalone = [key[len("message:") :] for key in page_keys if key.startswith("message:")]
            conditions: list[str] = []
            msg_params: list[object] = [session_id]
            if normal:
                conditions.append("turn_id IN (" + ",".join("?" for _ in normal) + ")")
                msg_params.extend(normal)
            if standalone:
                conditions.append("id IN (" + ",".join("?" for _ in standalone) + ")")
                msg_params.extend(standalone)
            msg_rows = connection.execute(
                "SELECT rowid AS rowid, * FROM messages WHERE session_id = ? AND ("
                + " OR ".join(conditions)
                + ") ORDER BY rowid ASC",
                msg_params,
            ).fetchall()
        finally:
            connection.close()
        messages = [_row_to_message(row) for row in msg_rows]
        next_cursor = int(msg_rows[0]["rowid"]) if has_more and msg_rows else None
        return HistoryPage(messages=messages, has_more=has_more, next_cursor=next_cursor)

    def last_user_message(self, session_id: str) -> MessageRow | None:
        connection = self._database.connect()
        try:
            row = connection.execute(
                "SELECT * FROM messages WHERE session_id = ? AND role = 'user' "
                "ORDER BY created_at DESC, rowid DESC LIMIT 1",
                (session_id,),
            ).fetchone()
        finally:
            connection.close()
        return _row_to_message(row) if row is not None else None

    def last_proactive_message(self, session_id: str) -> MessageRow | None:
        connection = self._database.connect()
        try:
            row = connection.execute(
                "SELECT * FROM messages WHERE session_id = ? AND proactive = 1 "
                "ORDER BY created_at DESC, rowid DESC LIMIT 1",
                (session_id,),
            ).fetchone()
        finally:
            connection.close()
        return _row_to_message(row) if row is not None else None

    def count_proactive_since(self, session_id: str, since_iso: str) -> int:
        """从 since_iso 起主动发起的**回合数**（同一 turn 的多条气泡只算一次）。"""
        connection = self._database.connect()
        try:
            row = connection.execute(
                "SELECT COUNT(DISTINCT turn_id) AS count FROM messages "
                "WHERE session_id = ? AND proactive = 1 AND created_at >= ? "
                "AND turn_id IS NOT NULL",
                (session_id, since_iso),
            ).fetchone()
        finally:
            connection.close()
        return int(row["count"]) if row is not None else 0


def _row_to_message(row: sqlite3.Row) -> MessageRow:
    """sqlite3.Row → MessageRow（兼容旧库无 turn_id/proactive 的情形）。"""
    keys = row.keys()
    return MessageRow(
        id=str(row["id"]),
        session_id=str(row["session_id"]),
        role=str(row["role"]),
        content=str(row["content"]),
        created_at=str(row["created_at"]),
        turn_id=row["turn_id"] if "turn_id" in keys else None,
        proactive=bool(row["proactive"]) if "proactive" in keys else False,
    )
