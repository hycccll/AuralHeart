"""最小 SQLite 层：``settings``（T7-2a）、``memories``（T4-2）、
``sessions`` / ``messages``（T3-3 的 L4 历史用）。

只建 P0 实际用到的表与字段：``settings`` 供设置读写；``memories`` 存记忆原文 +
最小元数据（sessionId/type/sourceTag/createdAt/importance）；``sessions`` /
``messages`` 只存 L4 需要的会话 id、角色、原文与时间。``person_state`` 存
M5-2 的六维 PersonModel，``person_history`` 存每次更新的审计快照。
P1 的 memory_meta/world 等表一律不提前建。

数据文件位置（只落 I 盘工作区）：

- 环境变量 ``AURALHEART_DATA_DIR`` 优先；
- 否则 ``<当前工作目录>/data/auralheart.db``（dev 时即 ``services/core/data``）。

``*.db`` 已在 .gitignore 中，不会被提交；这里也不写日志内容（settings 可能含
api_key，日志只记 key 名，不记 value）。
"""

from __future__ import annotations

import os
import sqlite3
from collections.abc import Mapping
from datetime import UTC, datetime
from pathlib import Path

#: 数据目录环境变量（部署/测试可覆盖）。
DATA_DIR_ENV = "AURALHEART_DATA_DIR"

#: 数据库文件名。
DEFAULT_DB_FILENAME = "auralheart.db"

_SCHEMA = """
CREATE TABLE IF NOT EXISTS settings (
    key        TEXT PRIMARY KEY,
    value      TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

-- T4-2：记忆原文 append-only（只 INSERT，不提供 UPDATE/DELETE 接口）。
-- 衰减 D/S/E/F 是读取时派生量（T4-3），不落字段；P0 只存实际用到的元数据。
CREATE TABLE IF NOT EXISTS memories (
    id         TEXT PRIMARY KEY,
    session_id TEXT NOT NULL,
    content    TEXT NOT NULL,
    type       TEXT NOT NULL,
    source_tag TEXT NOT NULL,
    created_at TEXT NOT NULL,
    importance REAL NOT NULL,
    reasoning  TEXT,
    feeling_json TEXT,
    refs_json  TEXT,
    s          REAL NOT NULL DEFAULT 0.7,
    d0         REAL NOT NULL DEFAULT 0.8,
    e0         REAL NOT NULL DEFAULT 0.6,
    c          REAL NOT NULL DEFAULT 0.2,
    i          REAL NOT NULL DEFAULT 0.1,
    f0         INTEGER NOT NULL DEFAULT 1,
    last_recalled_at TEXT,
    recall_count INTEGER NOT NULL DEFAULT 0
);

-- 第三层记忆：澄音整理的相处摘要（版本化只追加；每个条目带记忆来源 id）。
CREATE TABLE IF NOT EXISTS memory_summaries (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id    TEXT NOT NULL,
    version       INTEGER NOT NULL,
    sections_json TEXT NOT NULL,
    sources_json  TEXT NOT NULL,
    model         TEXT NOT NULL,
    trigger       TEXT NOT NULL DEFAULT 'manual',
    created_at    TEXT NOT NULL,
    evidence_hash TEXT NOT NULL DEFAULT '',
    UNIQUE(session_id, version)
);

-- T3-3：最少会话/消息表，只服务 L4「最近 N 轮对话」，不建 P1 字段。
CREATE TABLE IF NOT EXISTS sessions (
    id         TEXT PRIMARY KEY,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS messages (
    id         TEXT PRIMARY KEY,
    session_id TEXT NOT NULL,
    role       TEXT NOT NULL,
    content    TEXT NOT NULL,
    created_at TEXT NOT NULL,
    turn_id    TEXT,
    proactive  INTEGER NOT NULL DEFAULT 0
);

-- Layer 2 原文检索索引（FTS5 trigram）；旧库由 ConversationStore 一次性重建。
CREATE VIRTUAL TABLE IF NOT EXISTS messages_fts USING fts5(
    content,
    tokenize='trigram'
);
CREATE TRIGGER IF NOT EXISTS messages_fts_ai AFTER INSERT ON messages BEGIN
    INSERT INTO messages_fts(rowid, content) VALUES (new.rowid, new.content);
END;
CREATE TRIGGER IF NOT EXISTS messages_fts_ad AFTER DELETE ON messages BEGIN
    DELETE FROM messages_fts WHERE rowid = old.rowid;
END;
CREATE TRIGGER IF NOT EXISTS messages_fts_au AFTER UPDATE OF content ON messages BEGIN
    DELETE FROM messages_fts WHERE rowid = old.rowid;
    INSERT INTO messages_fts(rowid, content) VALUES (new.rowid, new.content);
END;

-- M5-2：六维 PersonModel；person_history 只追加审计快照。
CREATE TABLE IF NOT EXISTS person_state (
    session_id TEXT PRIMARY KEY,
    trust      REAL NOT NULL DEFAULT 0.3,
    attachment REAL NOT NULL DEFAULT 0.3,
    familiarity REAL NOT NULL DEFAULT 0.3,
    loss       REAL NOT NULL DEFAULT 0.0,
    significance REAL NOT NULL DEFAULT 0.3,
    boundary_comfort REAL NOT NULL DEFAULT 0.5,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS person_history (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id  TEXT NOT NULL,
    trust       REAL NOT NULL,
    attachment  REAL NOT NULL,
    familiarity REAL NOT NULL,
    loss        REAL NOT NULL,
    significance REAL NOT NULL,
    boundary_comfort REAL NOT NULL,
    cause       TEXT NOT NULL,
    created_at  TEXT NOT NULL
);

-- 澄音自己的房间/世界状态：由她的行为和 tick 改，客户端只读（无用户直控入口）。
CREATE TABLE IF NOT EXISTS world_state (
    session_id       TEXT PRIMARY KEY,
    lamp_on          INTEGER NOT NULL DEFAULT 0,
    lamp_changed_at  TEXT,
    lamp_reason      TEXT,
    lamp_changed_by  TEXT,
    updated_at       TEXT NOT NULL
);
"""


def default_data_dir() -> Path:
    """默认数据目录；优先环境变量，其次 ``<cwd>/data``。"""
    configured = os.environ.get(DATA_DIR_ENV, "").strip()
    if configured:
        return Path(configured)
    return Path.cwd() / "data"


def default_db_path() -> Path:
    """默认数据库文件路径。"""
    return default_data_dir() / DEFAULT_DB_FILENAME


def utc_now_iso() -> str:
    """当前 UTC 时间的 ISO 字符串（写库与记忆 created_at 共用）。"""
    return datetime.now(UTC).isoformat(timespec="seconds")


_MEMORY_COLUMN_MIGRATIONS: dict[str, str] = {
    "reasoning": "TEXT",
    "feeling_json": "TEXT",
    "refs_json": "TEXT",
    "s": "REAL NOT NULL DEFAULT 0.7",
    "d0": "REAL NOT NULL DEFAULT 0.8",
    "e0": "REAL NOT NULL DEFAULT 0.6",
    "c": "REAL NOT NULL DEFAULT 0.2",
    "i": "REAL NOT NULL DEFAULT 0.1",
    "f0": "INTEGER NOT NULL DEFAULT 1",
    "last_recalled_at": "TEXT",
    "recall_count": "INTEGER NOT NULL DEFAULT 0",
}

_PERSON_COLUMN_MIGRATIONS: dict[str, str] = {
    "familiarity": "REAL NOT NULL DEFAULT 0.3",
    "loss": "REAL NOT NULL DEFAULT 0.0",
    "significance": "REAL NOT NULL DEFAULT 0.3",
    "boundary_comfort": "REAL NOT NULL DEFAULT 0.5",
}


class Database:
    """最小 SQLite 封装：每次操作新建连接（线程池里调用也安全）。

    ``connect()`` 会顺带 ``CREATE TABLE IF NOT EXISTS``，因此「启动自动建表」
    不需要额外的迁移；B3 不做 alembic。
    """

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)

    def connect(self) -> sqlite3.Connection:
        """打开连接并确保表结构存在（首次调用即自动建表）。"""
        self.path.parent.mkdir(parents=True, exist_ok=True)
        connection = sqlite3.connect(self.path)
        connection.row_factory = sqlite3.Row
        connection.executescript(_SCHEMA)
        columns = {str(row[1]) for row in connection.execute("PRAGMA table_info(messages)")}
        if "turn_id" not in columns:
            # 旧库补列（新库已在 CREATE TABLE 里；不新增迁移框架）。
            connection.execute("ALTER TABLE messages ADD COLUMN turn_id TEXT")
            connection.commit()
        if "proactive" not in columns:
            connection.execute(
                "ALTER TABLE messages ADD COLUMN proactive INTEGER NOT NULL DEFAULT 0"
            )
            connection.commit()
        memory_columns = {str(row[1]) for row in connection.execute("PRAGMA table_info(memories)")}
        for name, ddl in _MEMORY_COLUMN_MIGRATIONS.items():
            if name not in memory_columns:
                connection.execute(f"ALTER TABLE memories ADD COLUMN {name} {ddl}")
        person_columns = {
            str(row[1]) for row in connection.execute("PRAGMA table_info(person_state)")
        }
        for name, ddl in _PERSON_COLUMN_MIGRATIONS.items():
            if name not in person_columns:
                connection.execute(f"ALTER TABLE person_state ADD COLUMN {name} {ddl}")
        summary_columns = {
            str(row[1]) for row in connection.execute("PRAGMA table_info(memory_summaries)")
        }
        if "evidence_hash" not in summary_columns:
            connection.execute(
                "ALTER TABLE memory_summaries ADD COLUMN evidence_hash TEXT NOT NULL DEFAULT ''"
            )
        connection.commit()
        return connection

    def get_settings(self) -> dict[str, str]:
        """读出全部设置项（key → value 字符串）。"""
        connection = self.connect()
        try:
            rows = connection.execute("SELECT key, value FROM settings").fetchall()
        finally:
            connection.close()
        return {str(row["key"]): str(row["value"]) for row in rows}

    def put_settings(self, values: Mapping[str, str]) -> None:
        """批量写入/覆盖设置项（单事务）；value 由调用方转成字符串。"""
        if not values:
            return
        now = utc_now_iso()
        connection = self.connect()
        try:
            with connection:
                connection.executemany(
                    "INSERT INTO settings(key, value, updated_at) VALUES(?, ?, ?) "
                    "ON CONFLICT(key) DO UPDATE SET value = excluded.value, "
                    "updated_at = excluded.updated_at",
                    [(key, value, now) for key, value in values.items()],
                )
        finally:
            connection.close()
