"""角色状态只读接口：给界面左侧状态栏提供 PersonModel 六维数据。"""

from __future__ import annotations

import sqlite3
from dataclasses import asdict
from typing import Any

from fastapi import FastAPI, Query
from fastapi.responses import JSONResponse

from emotion.person import PersonStore


def register_character_routes(app: FastAPI, store: PersonStore | None) -> None:
    @app.get("/character/state")
    def character_state(session_id: str = Query(default="lingxin", min_length=1)) -> Any:
        if store is None:
            return {"sessionId": session_id, "state": None}
        try:
            state = store.get(session_id)
        except (sqlite3.Error, OSError):
            return JSONResponse(
                status_code=500,
                content={"code": "storage_error", "message": "角色状态读取失败，请稍后重试"},
            )
        return {"sessionId": session_id, "state": asdict(state)}
