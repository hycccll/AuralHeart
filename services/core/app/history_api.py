"""聊天历史分页 HTTP 接口：GET /history（按轮，cursor 为 rowid）。"""

from __future__ import annotations

import sqlite3
from typing import Any

from fastapi import FastAPI, Query
from fastapi.responses import JSONResponse

from memory.sessions import ConversationStore, MessageRow


def _payload(message: MessageRow) -> dict[str, Any]:
    return {
        "id": message.id,
        "role": message.role,
        "content": message.content,
        "createdAt": message.created_at,
        "turnId": message.turn_id,
        "proactive": message.proactive,
    }


def register_history_routes(app: FastAPI, conversations: ConversationStore | None) -> None:
    @app.get("/history")
    def history(
        session_id: str = Query(default="lingxin", min_length=1),
        limit: int = Query(default=12, ge=1, le=50),
        before: int | None = Query(default=None, ge=1),
    ) -> Any:
        if conversations is None:
            return {"sessionId": session_id, "messages": [], "hasMore": False, "nextCursor": None}
        try:
            page = conversations.history_page(session_id, limit_turns=limit, before_rowid=before)
        except (sqlite3.Error, OSError):
            return JSONResponse(
                status_code=500,
                content={"code": "storage_error", "message": "历史读取失败，请稍后重试"},
            )
        return {
            "sessionId": session_id,
            "messages": [_payload(message) for message in page.messages],
            "hasMore": page.has_more,
            "nextCursor": page.next_cursor,
        }
