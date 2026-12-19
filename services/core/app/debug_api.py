"""调试模式 HTTP 接口：仅当设置 debug_enabled 时返回最近若干轮的上下文/检索/思考。"""

from __future__ import annotations

from typing import Any

from fastapi import FastAPI, Query
from fastapi.responses import JSONResponse

from config.settings import SettingsService
from session.debug_trace import DebugTraceStore


def register_debug_routes(app: FastAPI, settings: SettingsService, store: DebugTraceStore) -> None:
    @app.get("/debug/traces")
    def get_debug_traces(
        limit: int = Query(default=10, ge=1, le=20),
        session_id: str | None = Query(default=None),
    ) -> Any:
        try:
            enabled = settings.snapshot().debug_enabled
        except Exception:
            return JSONResponse(
                status_code=500,
                content={"code": "storage_error", "message": "读取调试设置失败"},
            )
        if not enabled:
            return {"enabled": False, "traces": [], "limit": limit}
        traces = store.recent(limit, session_id=session_id)
        return {"enabled": True, "traces": traces, "limit": limit}

    @app.delete("/debug/traces")
    def clear_debug_traces() -> Any:
        store.clear()
        return {"cleared": True}
