"""聆心 core 服务入口：FastAPI 应用（GET /healthz、HTTP /settings、WS /ws）。

- ``GET /healthz``：sidecar 探测（T1-5）。
- ``GET /settings`` / ``PATCH /settings``：T7-2a 设置最小读写。§8 只定义了 C→S 的
  ``settings.get`` / ``settings.patch``、没有 S→C 成功响应（见
  ``docs/协议消息说明.md`` §6-2），因此按该文档的备选方案走 HTTP 辅助接口完成
  「请求→拿到数据」闭环；前端 F3 联调用 ``fetch`` 即可。
- ``WS /ws``：T1-2 协议连接 → ``session.open`` 握手 → 按消息 ``type`` 分发，
  含心跳、错误码与 envelope 级 traceId；``chat.send`` 目前仍是桩回显，T2-6 接
  ModelProvider。

设置存 ``data/auralheart.db``（``AURALHEART_DATA_DIR`` 可覆盖），启动首次访问
自动建表；每次读取都查库，所以「保存后立即生效」（T2-6 的 chat.send 会通过
``app.state.settings_service.model_config()`` 取最新配置）。
"""

from __future__ import annotations

import logging
import sqlite3
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI, WebSocket
from fastapi.responses import JSONResponse

from agent.tools import MemoryToolbox
from app import __version__
from app.character_api import register_character_routes
from app.cors import add_cors
from app.debug_api import register_debug_routes
from app.history_api import register_history_routes
from app.memory_api import register_memory_routes
from app.weather_api import register_weather_routes
from config.settings import SettingsError, SettingsService
from context.assembler import ContextAssembler
from emotion.person import PersonStore
from memory.consolidation import MemoryConsolidationService
from memory.db import Database, default_db_path
from memory.retrieval import MemoryRetriever
from memory.retrieval_contract import MemoryRetrieverLike
from memory.semantic import ChromaSemanticIndex
from memory.sessions import ConversationStore
from memory.store import MemoryStore
from memory.summary import MemorySummaryStore
from memory.writeback import MemoryWriteback
from session.chat import ChatRuntime
from session.debug_trace import DebugTraceStore
from session.handlers import build_default_registry
from session.hub import ConnectionHub
from session.proactive import ProactiveService
from session.registry import HandlerRegistry
from session.ws import ServerConfig, WebSocketEndpoint
from world.service import WorldService
from world.store import WorldStore
from world.tick import WorldTickService

logger = logging.getLogger(__name__)

_STORAGE_ERROR_TEXT = "设置读写失败，请稍后重试"


def _configure_default_logging() -> None:
    """日志兜底：未被外部 logging 配置接管时输出 INFO（含 traceId）。

    T7-1 的 ConfigManager 接入后可替换本函数；这里只在 root 无 handler 时生效，
    避免 pytest/uvicorn 已有配置被覆盖。
    """
    if not logging.getLogger().handlers:
        logging.basicConfig(
            level=logging.INFO,
            format="%(levelname)s %(name)s %(message)s",
        )


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    _configure_default_logging()
    proactive = getattr(app.state, "proactive_service", None)
    if proactive is not None:
        await proactive.start()
    consolidation = getattr(app.state, "memory_consolidation", None)
    if consolidation is not None:
        consolidation.start()
    world_tick = getattr(app.state, "world_tick", None)
    if world_tick is not None:
        world_tick.start()
    try:
        yield
    finally:
        if world_tick is not None:
            await world_tick.aclose()
        if consolidation is not None:
            await consolidation.aclose()
        if proactive is not None:
            await proactive.stop()
        # T4-7：退出前把写回队列里已入队的记忆写完，避免丢数据。
        runtime = getattr(app.state, "chat_runtime", None)
        writeback = getattr(runtime, "writeback", None)
        if writeback is not None:
            await writeback.aclose()


def create_app(
    *,
    config: ServerConfig | None = None,
    registry: HandlerRegistry | None = None,
    settings_service: SettingsService | None = None,
    chat_runtime: ChatRuntime | None = None,
    memory_store: MemoryStore | None = None,
    summary_store: MemorySummaryStore | None = None,
    retriever: MemoryRetrieverLike | None = None,
    enable_auto_consolidation: bool | None = None,
    world_service: WorldService | None = None,
    enable_world_tick: bool | None = None,
) -> FastAPI:
    """构建 FastAPI 应用（测试与 uvicorn 共用；可注入 WS 配置/注册表/设置/聊天运行时）。"""
    app = FastAPI(title="聆心 Core", version=__version__, lifespan=lifespan)

    # T1-5：webview（vite/tauri origin）跨源访问 /healthz 等需要 CORS 头，
    # 允许来源从配置/环境变量读，见 app/cors.py 与 docs/CORS与sidecar地址.md。
    add_cors(app)

    ws_config = config if config is not None else ServerConfig()
    ws_registry = registry if registry is not None else build_default_registry()

    # 设置服务：注入优先（测试/联调），否则用默认数据目录（首次读写才建库）。
    settings = (
        settings_service
        if settings_service is not None
        else SettingsService(Database(default_db_path()))
    )
    app.state.settings_service = settings

    # T2-6 聊天运行时：每回合读最新设置建 provider（保存设置后无需重启）。
    # T4-7 写回：默认运行时挂一个异步写回队列，chat.done 之后提交、不阻塞回复。
    if chat_runtime is not None:
        runtime = chat_runtime
        memory_store = memory_store or MemoryStore(Database(default_db_path()))
    else:
        database = Database(default_db_path())
        store = MemoryStore(database)
        memory_store = memory_store or store
        conversations = ConversationStore(database)
        runtime = ChatRuntime(
            settings,
            writeback=MemoryWriteback(store),
            retriever=retriever
            if retriever is not None
            else MemoryRetriever(
                store, semantic=ChromaSemanticIndex(default_db_path().parent / "chroma")
            ),
            conversations=conversations,
            assembler=ContextAssembler(conversations),
            person_store=PersonStore(database),
            debug=DebugTraceStore(),
            tools=MemoryToolbox(store),
        )
    # 可替换的记忆后端：传入 retriever 时，即使注入了 chat_runtime 也使用它（新记忆系统入口）。
    if retriever is not None:
        runtime.retriever = retriever
    debug_store = runtime.debug if runtime.debug is not None else DebugTraceStore()
    runtime.debug = debug_store
    runtime.bubble_delay_s = ws_config.bubble_delay_s
    if summary_store is None:
        summary_store = MemorySummaryStore(memory_store.database, memory_store)
    runtime.summaries = summary_store
    if enable_auto_consolidation is None:
        # 生产 create_app() 默认开启；测试注入 runtime 时默认不启动后台任务。
        enable_auto_consolidation = chat_runtime is None
    consolidation: MemoryConsolidationService | None = None
    if enable_auto_consolidation:
        consolidation = MemoryConsolidationService(
            runtime=runtime,
            memories=memory_store,
            summaries=summary_store,
        )
    runtime.consolidation = consolidation
    app.state.memory_consolidation = consolidation
    app.state.chat_runtime = runtime
    app.state.memory_retriever = runtime.retriever
    app.state.debug_store = debug_store
    app.state.memory_store = memory_store
    app.state.memory_summary_store = summary_store
    register_memory_routes(
        app,
        memory_store,
        summaries=summary_store,
        runtime=runtime,
        consolidation=consolidation,
    )
    register_history_routes(app, runtime.conversations)
    register_character_routes(app, runtime.person_store)
    register_weather_routes(app)
    register_debug_routes(app, runtime.settings, debug_store)

    hub = ConnectionHub()
    # 澄音自己的生活房间：生产默认创建 + 启 tick；测试注入 chat_runtime 时默认保持无 world。
    if world_service is None and chat_runtime is None:
        world_service = WorldService(WorldStore(memory_store.database), hub)
    if world_service is not None:
        runtime.world = world_service
        if world_service.hub is None:
            world_service.hub = hub
    if enable_world_tick is None:
        enable_world_tick = chat_runtime is None and world_service is not None
    world_tick = (
        WorldTickService(world_service) if enable_world_tick and world_service is not None else None
    )
    app.state.world_service = world_service
    app.state.world_tick = world_tick
    endpoint = WebSocketEndpoint(ws_registry, ws_config, runtime, hub=hub)
    app.state.hub = hub
    app.state.proactive_service = ProactiveService(runtime, hub)
    # 暴露给测试与后续任务接线（注册新 handler / 检查配置），不参与线上协议。
    app.state.ws_config = ws_config
    app.state.handler_registry = ws_registry

    @app.get("/healthz")
    async def healthz() -> dict[str, str]:
        """健康检查：返回服务状态与包版本。"""
        return {"status": "ok", "version": __version__}

    @app.get("/settings")
    def get_settings() -> Any:
        """读取设置快照：**不返回 api_key 明文**，只给 has_api_key。"""
        try:
            return settings.snapshot().to_payload()
        except (sqlite3.Error, OSError):
            # 只留异常栈，不把存储内容/设置值写日志（可能含密钥）。
            logger.exception("读取设置失败")
            return JSONResponse(
                status_code=500,
                content={"code": "storage_error", "message": _STORAGE_ERROR_TEXT},
            )

    @app.patch("/settings")
    def patch_settings(values: dict[str, Any] | None = None) -> Any:
        """部分更新设置并立即生效；非法值回 invalid_settings，存储失败回 storage_error。"""
        try:
            return settings.patch(values or {}).to_payload()
        except SettingsError as exc:
            return JSONResponse(
                status_code=422,
                content={"code": "invalid_settings", "message": str(exc)},
            )
        except (sqlite3.Error, OSError):
            logger.exception("写入设置失败")
            return JSONResponse(
                status_code=500,
                content={"code": "storage_error", "message": _STORAGE_ERROR_TEXT},
            )

    @app.websocket("/ws")
    async def ws(websocket: WebSocket) -> None:
        """协议 WS 入口：连接生命周期与分发见 ``session.ws``。"""
        await endpoint.handle(websocket)

    return app


app = create_app()
