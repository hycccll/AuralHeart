"""记忆管理 HTTP 接口（settings 同一套 HTTP 辅助方案）：列表 / 用户删除 / 导出。

- 不做内容更新；删除只在用户二次确认后由管理页调用；
- 列表/导出都按 session 过滤（P0 单会话默认 ``lingxin``），不返回跨角色记忆；
- 失败只回可读 code，不把异常栈/原文写日志。
"""

from __future__ import annotations

import sqlite3
from datetime import UTC, datetime
from typing import Any

from fastapi import FastAPI, Query
from fastapi.responses import JSONResponse

from memory.store import MemoryRecord, MemoryStore


def _payload(record: MemoryRecord) -> dict[str, Any]:
    return {
        "id": record.id,
        "sessionId": record.session_id,
        "content": record.content,
        "type": record.type,
        "sourceTag": record.source_tag,
        "importance": record.importance,
        "createdAt": record.created_at,
        "lastRecalledAt": record.last_recalled_at,
        "recallCount": record.recall_count,
    }


def _storage_error() -> JSONResponse:
    return JSONResponse(
        status_code=500, content={"code": "storage_error", "message": "记忆读写失败，请稍后重试"}
    )


def register_memory_routes(app: FastAPI, store: MemoryStore) -> None:
    @app.get("/memories")
    def list_memories(
        session_id: str = Query(default="lingxin", min_length=1),
        limit: int = Query(default=200, ge=1, le=1000),
    ) -> Any:
        try:
            records = store.recent(session_id, limit=limit)
        except (sqlite3.Error, OSError):
            return _storage_error()
        return {"memories": [_payload(record) for record in records], "total": len(records)}

    @app.get("/memories/export")
    def export_memories(
        session_id: str = Query(default="lingxin", min_length=1),
    ) -> Any:
        try:
            records = store.recent(session_id, limit=100_000)
        except (sqlite3.Error, OSError):
            return _storage_error()
        return {
            "sessionId": session_id,
            "exportedAt": datetime.now(UTC).isoformat(timespec="seconds"),
            "memories": [_payload(record) for record in records],
        }

    @app.delete("/memories/{memory_id}")
    def delete_memory(memory_id: str) -> Any:
        try:
            removed = store.delete(memory_id)
        except (sqlite3.Error, OSError):
            return _storage_error()
        if not removed:
            return JSONResponse(
                status_code=404,
                content={"code": "not_found", "message": "记忆不存在或已删除"},
            )
        return {"deleted": memory_id}
