"""记忆管理 HTTP 接口（settings 同一套 HTTP 辅助方案）：列表 / 用户删除 / 导出。

- 不做内容更新；删除只在用户二次确认后由管理页调用；
- 列表/导出都按 session 过滤（P0 单会话默认 ``lingxin``），不返回跨角色记忆；
- 失败只回可读 code，不把异常栈/原文写日志。
"""

from __future__ import annotations

import asyncio
import sqlite3
from datetime import UTC, datetime
from typing import Any, Protocol

from fastapi import FastAPI, Query
from fastapi.responses import JSONResponse

from config.settings import SettingsError
from memory.consolidation import MemoryConsolidationService
from memory.store import MemoryRecord, MemoryStore
from memory.summary import (
    SECTION_LABELS,
    SECTION_ORDER,
    MemorySummary,
    MemorySummaryStore,
    SummaryEmptyError,
    SummaryError,
    generate_memory_summary,
)
from providers.errors import ModelError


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


def _summary_payload(
    summary: MemorySummary, store: MemoryStore, version_count: int
) -> dict[str, Any]:
    sources: list[dict[str, Any]] = []
    for source_id in summary.source_ids():
        record = store.get(source_id)
        sources.append(
            {
                "id": source_id,
                "content": record.content if record is not None else None,
                "type": record.type if record is not None else None,
                "createdAt": record.created_at if record is not None else None,
            }
        )
    return {
        "id": summary.id,
        "sessionId": summary.session_id,
        "version": summary.version,
        "createdAt": summary.created_at,
        "model": summary.model,
        "trigger": summary.trigger,
        "sections": [
            {
                "id": key,
                "title": SECTION_LABELS[key],
                "items": [
                    {"text": item.text, "sources": list(item.sources)}
                    for item in summary.sections.get(key, ())
                ],
            }
            for key in SECTION_ORDER
        ],
        "sources": sources,
        "staleSourceCount": sum(1 for source in sources if source["content"] is None),
        "versionCount": version_count,
    }


def _summary_state(
    summaries: MemorySummaryStore,
    store: MemoryStore,
    session_id: str,
    consolidation: MemoryConsolidationService | None = None,
) -> Any:
    try:
        summary = summaries.latest(session_id)
        version_count = summaries.version_count(session_id)
        payload = _summary_payload(summary, store, version_count) if summary is not None else None
        result: dict[str, Any] = {"summary": payload, "versionCount": version_count}
        if consolidation is not None:
            result["auto"] = consolidation.status(session_id)
    except (sqlite3.Error, OSError, ValueError):
        return _storage_error()
    return result


def _summary_error_response(exc: Exception) -> JSONResponse:
    if isinstance(exc, SummaryEmptyError):
        return JSONResponse(status_code=422, content={"code": "summary_empty", "message": str(exc)})
    if isinstance(exc, SummaryError):
        return JSONResponse(
            status_code=422, content={"code": "summary_invalid", "message": str(exc)}
        )
    if isinstance(exc, SettingsError):
        return JSONResponse(
            status_code=422, content={"code": "invalid_settings", "message": str(exc)}
        )
    if isinstance(exc, ModelError):
        return JSONResponse(
            status_code=502, content={"code": "model_unavailable", "message": str(exc)}
        )
    if isinstance(exc, (sqlite3.Error, OSError)):
        return _storage_error()
    return JSONResponse(
        status_code=500, content={"code": "summary_failed", "message": "整理记忆失败，请稍后重试"}
    )


class SummaryRuntime(Protocol):
    """整理摘要只需的运行时面（ChatRuntime 满足；单测用假实现）。"""

    settings: Any

    def create_provider(self) -> Any: ...


def register_memory_routes(
    app: FastAPI,
    store: MemoryStore,
    *,
    summaries: MemorySummaryStore | None = None,
    runtime: SummaryRuntime | None = None,
    consolidation: MemoryConsolidationService | None = None,
) -> None:
    summary_store = summaries or MemorySummaryStore(store.database, store)
    consolidate_lock = asyncio.Lock()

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

    @app.get("/memory/summary")
    def get_memory_summary(
        session_id: str = Query(default="lingxin", min_length=1),
    ) -> Any:
        return _summary_state(summary_store, store, session_id, consolidation)

    @app.post("/memory/summary/consolidate")
    async def consolidate_memory_summary(payload: dict[str, Any] | None = None) -> Any:
        session_id = "lingxin"
        if payload is not None:
            raw_session = payload.get("session_id", "lingxin")
            if not isinstance(raw_session, str) or not raw_session.strip() or len(raw_session) > 64:
                return JSONResponse(
                    status_code=422,
                    content={"code": "invalid_session", "message": "session_id 不合法"},
                )
            session_id = raw_session.strip()
        if runtime is None and consolidation is None:
            return JSONResponse(
                status_code=503,
                content={
                    "code": "runtime_unavailable",
                    "message": "聊天运行时未就绪，暂时不能整理记忆",
                },
            )
        if consolidation is not None:
            try:
                await consolidation.consolidate_now(session_id, trigger="manual")
            except Exception as exc:
                return _summary_error_response(exc)
            return _summary_state(summary_store, store, session_id, consolidation)
        assert runtime is not None
        if consolidate_lock.locked():
            return JSONResponse(
                status_code=409,
                content={"code": "summary_busy", "message": "正在整理记忆，请稍候再试"},
            )
        async with consolidate_lock:
            provider = None
            try:
                config = runtime.settings.model_config()
                provider = runtime.create_provider()
                await generate_memory_summary(
                    session_id=session_id,
                    memories=store,
                    summaries=summary_store,
                    provider=provider,
                    model=config.model,
                    trigger="manual",
                )
            except SettingsError as exc:
                return JSONResponse(
                    status_code=422,
                    content={"code": "invalid_settings", "message": str(exc)},
                )
            except SummaryEmptyError as exc:
                return JSONResponse(
                    status_code=422,
                    content={"code": "summary_empty", "message": str(exc)},
                )
            except SummaryError as exc:
                return JSONResponse(
                    status_code=422,
                    content={"code": "summary_invalid", "message": str(exc)},
                )
            except ModelError as exc:
                return JSONResponse(
                    status_code=502,
                    content={"code": "model_unavailable", "message": str(exc)},
                )
            except (sqlite3.Error, OSError):
                return _storage_error()
            except Exception:
                return JSONResponse(
                    status_code=500,
                    content={"code": "summary_failed", "message": "整理记忆失败，请稍后重试"},
                )
            finally:
                if provider is not None:
                    await provider.aclose()
        return _summary_state(summary_store, store, session_id)
