"""聆心 core 服务入口：FastAPI 应用（GET /healthz、WS /ws）。

T1-2 起 ``WS /ws`` 由 ``session`` 包承载：连接 → ``session.open`` 握手 →
按消息 ``type`` 分发到可注册 handler，含心跳、错误码与 envelope 级 traceId。
业务链路（模型/记忆/意图）由 M2/M3/M4 的 handler 接入，本文件只做装配。
"""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI, WebSocket

from app import __version__
from app.cors import add_cors
from session.handlers import build_default_registry
from session.registry import HandlerRegistry
from session.ws import ServerConfig, WebSocketEndpoint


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
    # 其余启停逻辑（配置加载、providers 初始化等）由后续任务接入。
    yield


def create_app(
    *,
    config: ServerConfig | None = None,
    registry: HandlerRegistry | None = None,
) -> FastAPI:
    """构建 FastAPI 应用（测试与 uvicorn 共用；可注入 WS 配置/注册表）。"""
    app = FastAPI(title="聆心 Core", version=__version__, lifespan=lifespan)

    # T1-5：webview（vite/tauri origin）跨源访问 /healthz 等需要 CORS 头，
    # 允许来源从配置/环境变量读，见 app/cors.py 与 docs/CORS与sidecar地址.md。
    add_cors(app)

    ws_config = config if config is not None else ServerConfig()
    ws_registry = registry if registry is not None else build_default_registry()
    endpoint = WebSocketEndpoint(ws_registry, ws_config)
    # 暴露给测试与后续任务接线（注册新 handler / 检查配置），不参与线上协议。
    app.state.ws_config = ws_config
    app.state.handler_registry = ws_registry

    @app.get("/healthz")
    async def healthz() -> dict[str, str]:
        """健康检查：返回服务状态与包版本。"""
        return {"status": "ok", "version": __version__}

    @app.websocket("/ws")
    async def ws(websocket: WebSocket) -> None:
        """协议 WS 入口：连接生命周期与分发见 ``session.ws``。"""
        await endpoint.handle(websocket)

    return app


app = create_app()
