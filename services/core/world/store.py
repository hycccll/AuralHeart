"""world_state 的 SQLite 存储：状态只有世界服务能改，客户端只读。"""

from __future__ import annotations

import sqlite3

from memory.db import Database, utc_now_iso
from world.state import WorldState


def _row_to_state(row: sqlite3.Row) -> WorldState:
    return WorldState(
        session_id=str(row["session_id"]),
        lamp_on=bool(row["lamp_on"]),
        lamp_changed_at=row["lamp_changed_at"],
        lamp_reason=row["lamp_reason"],
        lamp_changed_by=row["lamp_changed_by"],
        updated_at=row["updated_at"],
    )


class WorldStore:
    def __init__(self, database: Database) -> None:
        self.database = database

    def get(self, session_id: str) -> WorldState:
        connection = self.database.connect()
        try:
            row = connection.execute(
                "SELECT * FROM world_state WHERE session_id = ?", (session_id,)
            ).fetchone()
        finally:
            connection.close()
        return _row_to_state(row) if row is not None else WorldState(session_id=session_id)

    def set_lamp(
        self,
        session_id: str,
        on: bool,
        *,
        reason: str,
        source: str,
        at: str | None = None,
    ) -> tuple[WorldState, bool]:
        """幂等写台灯状态；值没变时返回原状态与 False，不刷新 changed_at/reason。"""
        current = self.get(session_id)
        if current.lamp_on == on:
            return current, False
        stamp = at or utc_now_iso()
        connection = self.database.connect()
        try:
            with connection:
                connection.execute(
                    "INSERT INTO world_state("
                    "session_id, lamp_on, lamp_changed_at, lamp_reason, lamp_changed_by, updated_at"
                    ") VALUES(?, ?, ?, ?, ?, ?) "
                    "ON CONFLICT(session_id) DO UPDATE SET "
                    "lamp_on = excluded.lamp_on, "
                    "lamp_changed_at = excluded.lamp_changed_at, "
                    "lamp_reason = excluded.lamp_reason, "
                    "lamp_changed_by = excluded.lamp_changed_by, "
                    "updated_at = excluded.updated_at",
                    (session_id, int(on), stamp, reason, source, stamp),
                )
        finally:
            connection.close()
        return (
            WorldState(
                session_id=session_id,
                lamp_on=on,
                lamp_changed_at=stamp,
                lamp_reason=reason,
                lamp_changed_by=source,
                updated_at=stamp,
            ),
            True,
        )

    def list_session_ids(self) -> list[str]:
        """已知会话（world_state 与历史 sessions 的并集；新库可能为空）。"""
        connection = self.database.connect()
        try:
            rows = connection.execute(
                "SELECT session_id FROM world_state UNION SELECT id FROM sessions"
            ).fetchall()
        finally:
            connection.close()
        return sorted(str(row[0]) for row in rows if str(row[0]).strip())
