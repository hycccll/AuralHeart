"""聆心 core 服务入口：FastAPI 应用（GET /healthz、WS /ws）。

脚手架阶段（T0-3）只提供健康检查与最小心跳/回显的 WebSocket；
完整协议分发（连接/心跳/分发/错误码/traceId）由 T1-2 实现。
"""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI, WebSocket, WebSocketDisconnect

from app import __version__


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    # 脚手架阶段无启停逻辑；配置加载、providers 初始化等由后续任务接入。
    yield


def create_app() -> FastAPI:
    """构建 FastAPI 应用（测试与 uvicorn 共用）。"""
    app = FastAPI(title="聆心 Core", version=__version__, lifespan=lifespan)

    @app.get("/healthz")
    async def healthz() -> dict[str, str]:
        """健康检查：返回服务状态与包版本。"""
        return {"status": "ok", "version": __version__}

    @app.websocket("/ws")
    async def ws(ws: WebSocket) -> None:
        """最小 WS：接受连接后发送 hello，之后 ping→pong、其他文本→echo。"""
        await ws.accept()
        await ws.send_json({"type": "hello", "version": __version__})
        try:
            while True:
                text = await ws.receive_text()
                await ws.send_json(_minimal_reply(text))
        except WebSocketDisconnect:
            pass

    return app


def _minimal_reply(text: str) -> dict[str, Any]:
    """最小心跳/回显：JSON {"type":"ping"} → pong；其余文本原样 echo。"""
    try:
        data = json.loads(text)
    except (json.JSONDecodeError, TypeError):
        data = None
    if isinstance(data, dict) and data.get("type") == "ping":
        return {"type": "pong"}
    return {"type": "echo", "text": text}


app = create_app()
