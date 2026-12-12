"""T4-1 最小 SQLite 层（B3 先落 ``settings`` 一张表，T4-1 再补其余表）。

为什么先只有 settings：Demo-1 的断点在「设置页填完 → 聊天能读到」，所以先把
``settings`` 表、启动自动建表与「重启后数据仍在」做掉；``sessions`` /
``messages`` / ``memory_meta`` 由后续 T4-1 追加（同一 ``Database`` 上扩展）。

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


def _utc_now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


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
        now = _utc_now()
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
